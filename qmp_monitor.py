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

print("Мониторинг регистра my-i2c-device")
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