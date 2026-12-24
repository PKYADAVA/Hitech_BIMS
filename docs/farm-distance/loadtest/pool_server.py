"""A WSGI server with a fixed pool of request threads, like one gunicorn gthread worker.

gunicorn cannot run on Windows, so this stands in for it: THREADS threads serve
requests, the rest wait in the listen queue. One process of this = one worker.
Usage: python pool_server.py PORT THREADS
"""
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

import django
from django.core.wsgi import get_wsgi_application

port, threads = int(sys.argv[1]), int(sys.argv[2])
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "fd_perf_settings")
django.setup()
application = get_wsgi_application()


class Handler(WSGIRequestHandler):
    def log_message(self, *args):
        pass


class PoolServer(ThreadingMixIn, WSGIServer):
    request_queue_size = 256
    daemon_threads = True
    pool = ThreadPoolExecutor(max_workers=threads)

    def process_request(self, request, client_address):
        self.pool.submit(self.process_request_thread, request, client_address)


if __name__ == "__main__":
    make_server("127.0.0.1", port, application, server_class=PoolServer, handler_class=Handler).serve_forever()
