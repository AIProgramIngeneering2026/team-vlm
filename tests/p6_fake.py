"""Scripted real HTTP dependency; no provider credentials or Internet."""
import io
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from PIL import Image


def stamp(size=(16, 16)):
    out = io.BytesIO()
    Image.new('RGB', size, 'blue').save(out, format='PNG')
    return out.getvalue()


@contextmanager
def fake(replies):
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            index = len(calls)
            calls.append(self.path)
            status, content_type, body, delay = replies[min(index, len(replies) - 1)]
            time.sleep(delay)
            try:
                self.send_response(status)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01})
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/stamp.png', calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


GOOD = (200, 'image/png; charset=binary', stamp(), 0)
