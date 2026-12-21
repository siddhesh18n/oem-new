from django.http import HttpResponseForbidden
from django.utils.deprecation import MiddlewareMixin
import re

class SecurityMiddleware(MiddlewareMixin):
    def process_request(self, request):
        # Basic SQL injection protection
        sql_keywords = ['union', 'select', 'insert', 'drop', 'delete', 'update', 'or 1=1']
        for key, value in request.GET.items():
            if any(keyword in value.lower() for keyword in sql_keywords):
                return HttpResponseForbidden("Suspicious activity detected")
        return None