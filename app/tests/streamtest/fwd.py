"""127.0.0.1:18111 -> the player (a secure context for the page: http://127.0.0.1 counts as secure). Test only."""
import socket
import sys
import threading


def pipe(a, b):
    try:
        while True:
            d = a.recv(65536)
            if not d:
                break
            b.sendall(d)
    except OSError:
        pass
    finally:
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


l = socket.socket()
l.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
l.bind(("127.0.0.1", 18111))
l.listen(64)
while True:
    c, _ = l.accept()
    s = socket.create_connection((sys.argv[1], int(sys.argv[2])))
    for x, y in ((c, s), (s, c)):
        threading.Thread(target=pipe, args=(x, y), daemon=True).start()
