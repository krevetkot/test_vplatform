# Эмуляция I2C-устройства в QEMU

---

## Содержание

1. [Исходный код устройства (C)](#1-исходный-код-устройства-c)
2. [Исходный код программы на Python](#2-исходный-код-программы-на-python)
3. [Команда запуска QEMU](#3-команда-запуска-qemu)
4. [Вывод команд](#4-вывод-команд)
5. [Вывод Python-скрипта](#5-вывод-python-скрипта)
6. [Тест](#6-тест)

---

**В файле my_i2c_device.patch хранятся все изменения, сделанные в исходном репозитории qemu.**

## 1. Исходный код устройства (C)

Файл `hw/i2c/my_device.c` — реализация I2C slave-устройства для QEMU. Устройство содержит один 8-битный регистр, поддерживает чтение и запись через I2C, экспортирует регистр как QOM-свойство для доступа через QMP. При помощи макроса `DPRINTF` реализовано логирование.

```c
#include "qemu/osdep.h"
#include "hw/i2c/i2c.h"
#include "qom/object.h"
#include "qemu/log.h"
#include "hw/qdev-properties.h"
#include "qapi/visitor.h"

#define MY_DEVICE_DEBUG 1

#if MY_DEVICE_DEBUG
#define DPRINTF(fmt, ...) \
    fprintf(stderr, "\033[36m[my-i2c] %s:%d: " fmt "\033[0m\n", \
            __func__, __LINE__, ##__VA_ARGS__)
#else
#define DPRINTF(fmt, ...) \
    qemu_log_mask(LOG_UNIMP, "[my-i2c] %s: " fmt "\n", \
                  __func__, ##__VA_ARGS__)
#endif

typedef struct MyDeviceState {
    I2CSlave parent_obj;
    uint8_t reg;
} MyDeviceState;

#define TYPE_MY_DEVICE "my-i2c-device"
OBJECT_DECLARE_SIMPLE_TYPE(MyDeviceState, MY_DEVICE)

static int my_device_send(I2CSlave *s, uint8_t data) {
    MyDeviceState *dev = MY_DEVICE(s);
    DPRINTF("WRITE 0x%02x -> reg (was 0x%02x)", data, dev->reg);
    dev->reg = data;
    return 0;
}

static uint8_t my_device_recv(I2CSlave *s) {
    MyDeviceState *dev = MY_DEVICE(s);
    DPRINTF("READ reg -> 0x%02x", dev->reg);
    return dev->reg;
}

static int my_device_event(I2CSlave *s, enum i2c_event event) {
    DPRINTF("event %d", event);
    return 0;
}

static void my_device_get_reg(Object *obj, Visitor *v, const char *name,
                               void *opaque, Error **errp)
{
    MyDeviceState *dev = MY_DEVICE(obj);
    uint8_t val = dev->reg;
    visit_type_uint8(v, name, &val, errp);
}

static void my_device_set_reg(Object *obj, Visitor *v, const char *name,
                               void *opaque, Error **errp)
{
    MyDeviceState *dev = MY_DEVICE(obj);
    uint8_t val;
    if (!visit_type_uint8(v, name, &val, errp)) {
        return;
    }
    dev->reg = val;
    DPRINTF("QOM set reg = 0x%02x", val);
}

static void my_device_instance_init(Object *obj) {
    object_property_add(obj, "reg", "uint8",
                        my_device_get_reg,
                        my_device_set_reg,
                        NULL, NULL);
}

static void my_device_class_init(ObjectClass *klass, void *data) {
    I2CSlaveClass *k = I2C_SLAVE_CLASS(klass);
    k->send  = my_device_send;
    k->recv  = my_device_recv;
    k->event = my_device_event;
}

static const TypeInfo my_device_info = {
    .name          = TYPE_MY_DEVICE,
    .parent        = TYPE_I2C_SLAVE,
    .instance_size = sizeof(MyDeviceState),
    .instance_init = my_device_instance_init,
    .class_init    = my_device_class_init,
};

static void my_device_register(void) {
    type_register_static(&my_device_info);
}

type_init(my_device_register)
```

**`MyDeviceState`** — структура состояния устройства. По требованию QOM первым полем идёт `I2CSlave parent_obj`. Поле `reg` хранит регистр устройства.

**Колбэки I2C шины:**

- `my_device_send()` — вызывается когда Linux записывает байт на устройство
- `my_device_recv()` — вызывается когда Linux читает байт с устройства
- `my_device_event()` — вызывается при событиях шины: START (0), STOP (3), NACK (4)

**QOM-свойство `reg`** позволяет читать и писать значение регистра через QMP-команды `qom-get` и `qom-set` без участия Linux-гостя.

**Макрос `DPRINTF`** выводит цветные отладочные сообщения в stderr при `MY_DEVICE_DEBUG=1`, и переключается на `qemu_log_mask` при `MY_DEVICE_DEBUG=0` (без пересборки — флаг `-d unimp`).

---

## 2. Исходный код программы на Python

```python
import socket
import json
import time
import datetime

def send_qmp(sock, cmd):
    sock.sendall((json.dumps(cmd) + '\n').encode())
    time.sleep(0.1)
    return json.loads(sock.recv(4096))

sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
sock.connect('/tmp/qmp.sock')
sock.recv(4096)

send_qmp(sock, {"execute": "qmp_capabilities"})

print("Мониторинг регистра my-i2c-device (Ctrl+C для остановки)")
print("-" * 40)

while True:
    resp = send_qmp(sock, {
        "execute": "qom-get",
        "arguments": {
            "path": "/machine/unattached/device[31]",
            "property": "reg"
        }
    })
    val = resp.get("return", "?")
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] reg = 0x{val:02x} ({val})")
    time.sleep(1)
```

**Как работает скрипт:**

- Подключается к Unix-сокету `/tmp/qmp.sock`
- Отправляет `qmp_capabilities` — обязательный handshake для QMP
- В цикле каждую секунду выполняет команду `qom-get` с путём к устройству и свойством `reg`
- Выводит значение в шестнадцатеричном и десятичном форматах с временной меткой

---

## 3. Команда запуска QEMU

В качестве гостевой ОС выбрана Alpine Linux (образ `alpine-virt` — минимальный, оптимизированный для виртуализации).

```bash
~/qemu-build/qemu-system-x86_64 \
  -m 512M \
  -drive file=alpine-disk.qcow2,format=qcow2 \
  -boot c \
  -qmp unix:/tmp/qmp.sock,server,nowait \
  -nographic
```

### Параметры запуска

| Параметр | Назначение |
|---|---|
| `-m 512M` | Выделяет 512 МБ оперативной памяти гостевой ОС. Без этого параметра QEMU использует 128 МБ, что может быть недостаточно. |
| `-drive file=alpine-disk.qcow2,format=qcow2` | Подключает виртуальный диск в формате qcow2 с установленной Alpine Linux. Без него система не загрузится — нет носителя с ОС. |
| `-boot c` | Указывает загружаться с первого жёсткого диска (hard disk). Без него QEMU может попытаться загрузиться с сети или CD-ROM и зависнуть. |
| `-qmp unix:/tmp/qmp.sock,server,nowait` | Создаёт QMP-сокет для управления QEMU из Python-скрипта. `server` — QEMU слушает подключения. `nowait` — не ждёт клиента при старте. Без него Python-скрипт не сможет читать регистр устройства. |
| `-nographic` | Отключает графический вывод, перенаправляет консоль в терминал. Без него на сервере без дисплея QEMU упадёт с ошибкой «нет дисплея». |

### Конфигурация сетевой части

Сеть настроена через встроенный SLIRP (user-mode networking) — параметр не указывается явно, QEMU подключает его автоматически. SLIRP эмулирует стек TCP/IP внутри процесса QEMU без root-прав. Гость по DHCP получает IP-адрес. Это позволило Alpine скачать пакеты (`apk add i2c-tools`) через интернет.

### Конфигурация QMP-сокета

QMP (QEMU Machine Protocol) — JSON-протокол для управления QEMU. Сокет создаётся как Unix domain socket по пути `/tmp/qmp.sock`. Python-скрипт подключается к нему через `socket.AF_UNIX` и отправляет JSON-команды. Первая команда всегда `qmp_capabilities` — handshake. Затем `qom-get` читает свойства объектов QEMU (регистр устройства).

### Конфигурация I2C-шины

Устройство `my-i2c-device` регистрируется на SMBus шине машины `pc` (PIIX4 чипсет). Подключение выполнено в исходном коде QEMU — в файле `hw/i386/pc_piix.c` добавлена строка:

```c
i2c_slave_create_simple(pcms->smbus, "my-i2c-device", 0x42);
```

Адрес `0x42` выбран как свободный (адреса `0x50–0x57` заняты стандартными smbus-eeprom устройствами QEMU). Драйвер `i2c-piix4` в ядре Alpine подключает шину, после чего она доступна как `/dev/i2c-0`.

---

## 4. Вывод команд

### i2cdetect — обнаружение шины и устройства

Загрузка драйверов и сканирование шины:

```
localhost:~# modprobe i2c-piix4
localhost:~# modprobe i2c-dev
localhost:~# i2cdetect -l
i2c-0   smbus   SMBus PIIX4 adapter at 0700   SMBus adapter

localhost:~# i2cdetect -y 0
     0  1  2  3  4  5  6  7  8  9  a  b  c  d  e  f
00:                         -- -- -- -- -- -- -- -- 
10: -- -- -- -- -- -- -- -- -- -- -- -- -- -- -- -- 
20: -- -- -- -- -- -- -- -- -- -- -- -- -- -- -- -- 
30: -- -- -- -- -- -- -- -- -- -- -- -- -- -- -- -- 
40: -- -- [my-i2c] my_device_event:42: event 1
[my-i2c] my_device_event:42: event 3
42 -- -- -- -- -- -- -- -- -- -- -- -- --
50: 50 51 52 53 54 55 56 57 -- -- -- -- -- -- -- -- 
60: -- -- -- -- -- -- -- -- -- -- -- -- -- -- -- -- 
70: -- -- -- -- -- -- -- --
```

Устройство обнаружено на адресе `0x42`. В момент сканирования видны отладочные сообщения DPRINTF — события START (event 1) и STOP (event 3) I2C транзакции. Адреса `0x50–0x57` — стандартные smbus-eeprom QEMU.

### i2cget и i2cset — чтение и запись регистра

```
localhost:~# i2cget -y 0 0x42
[my-i2c] my_device_event:42: event 0
[my-i2c] my_device_recv:37: READ reg -> 0x00
[my-i2c] my_device_event:42: event 4
[my-i2c] my_device_event:42: event 3
0x00

localhost:~# i2cset -y 0 0x42 0xAB
[my-i2c] my_device_event:42: event 1
[my-i2c] my_device_send:30: WRITE 0xab -> reg (was 0x00)
[my-i2c] my_device_event:42: event 3

localhost:~# i2cget -y 0 0x42
[my-i2c] my_device_event:42: event 0
[my-i2c] my_device_recv:37: READ reg -> 0xab
[my-i2c] my_device_event:42: event 4
[my-i2c] my_device_event:42: event 3
0xab
```

Запись `0xAB` через `i2cset` вызвала `my_device_send()`, регистр сохранил значение. Последующий `i2cget` вернул `0xab` — запись и чтение работают корректно.

---

## 5. Вывод Python-скрипта

Демонстрация мониторинга в реальном времени. В процессе работы скрипта в Alpine выполнялись команды `i2cset` для изменения значения регистра:

```
Мониторинг регистра my-i2c-device (Ctrl+C для остановки)
----------------------------------------
[16:14:01] reg = 0x00 (0)
[16:14:02] reg = 0x00 (0)
[16:14:03] reg = 0x00 (0)
# --- в Alpine выполнено: i2cset -y 0 0x42 0xAB ---
[16:14:04] reg = 0xab (171)
[16:14:05] reg = 0xab (171)
[16:14:06] reg = 0xab (171)
# --- в Alpine выполнено: i2cset -y 0 0x42 0xFF ---
[16:14:07] reg = 0xff (255)
[16:14:08] reg = 0xff (255)
```

Скрипт немедленно отражает изменения регистра — задержка не более 1 секунды (интервал опроса). Это подтверждает корректную работу цепочки: Linux-гость → I2C-шина → `my_device_send()` → `reg` → QOM-свойство → QMP → Python.

---

## 6. Тест

**1.** Как создать дерево директорий `dir_a/dir_b` в домашней папке пользователя, а в ней пустой файл `test.txt`?

- [x] `mkdir -p ~/dir_a/dir_b && touch ~/dir_a/dir_b/test.txt`

---

**2.** Команда, выводящая список файлов с подробной информацией, включая скрытые, но исключая `.` и `..`:

- [x] `ls -lA`

---

**3.** Удалить `.log` файлы в `/var/log`, не изменявшиеся более 7 дней:

- [x] `find /var/log -name "*.log" -mtime +7 -exec rm {} \;`

---

**4.** Пары IP-адресов в одной подсети:

- [x] `192.168.1.10/24` и `192.168.1.20/24`
- [x] `172.16.10.5/23` и `172.16.11.6/23`
- [x] `192.168.1.130/25` и `192.168.1.140/25`

---

**5.** `ping` показывает 0% дошедших пакетов. Значит ли это что связности нет?

- [x] Нет, не значит. Возможно, на хосте-Б или где-то на маршруте закрыт icmp протокол

---

**6.** Верные действия при диагностике медленного сервиса:

- [x] Проверить загрузку CPU командой `mpstat`
- [x] Проверить загрузку CPU командой `top`
- [x] Проверить нагрузку на дисковую подсистему командой `iostat`
- [x] Проверить утилизацию памяти командой `top`
- [x] Проверить утилизацию памяти командой `free`
- [x] Проверить системный журнал
- [x] Проверить наличие свободного места на дисках

---

**7.** Верные утверждения о загрузке сервера:

- [x] Загрузка всех ядер CPU составляет больше 90% — скорее всего это ненормально
- [x] Задержки (latency) на дисках составляют около 1 сек — это может быть ненормально
- [x] swap раздел занят на 100% — это ненормально

---

**8.** Что означает ключ `-fPIC` для `gcc`?

- [x] Исполняемый файл должен не зависеть от позиции в памяти

---

**9.** Что выведет `false && echo 1 || echo 2 && echo 3`?

- [x] 2 и 3

---

**10.** Какие права доступа появятся в результате `chmod 3644 file`?

- [x] sgid и sticky

---

**11.** Что выведет `ps -ef | grep vim` если `vim` не запущен?

- [x] Все строки из вывода `ps`, в которых есть подстрока `vim`

---

**12.** Что означает `20` в выводе `ls -l`: `-rw-r--r-- 92 korg root 20 Feb 25 13:37 file`?

- [x] Размер файла в байтах

---

**13.** Что такое inode?

- [x] Структура, описывающая файл в файловой системе

---

**14.** Что делает утилита `strip`?

- [x] Удаляет символы из объектных файлов

---

**15.** Что делает команда `git rebase master`?

- [x] Переносит коммиты текущей ветки поверх коммитов `master`

---

**16.** Что делает команда `grep -ve foo -e bar baz`?

- [x] Выводит из файла `baz` все строки, кроме тех, в которых есть `foo` или `bar`

---

**17.** Что делает команда `sed samara syktyvkar`?

- [x] Выводит ошибку

---

**18.** Выберите верный вариант:

- [x] Верно
