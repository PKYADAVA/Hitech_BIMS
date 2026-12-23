"""Scratch middleware for load tests: counts database queries and time per request."""
import time

from django.db import connection


class Measure:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        count = [0]

        def wrapper(execute, sql, params, many, context):
            count[0] += 1
            return execute(sql, params, many, context)

        started = time.perf_counter()
        with connection.execute_wrapper(wrapper):
            response = self.get_response(request)
        response["X-DB-Queries"] = str(count[0])
        response["X-Server-Ms"] = str(round((time.perf_counter() - started) * 1000, 1))
        return response
