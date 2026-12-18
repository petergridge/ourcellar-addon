class IngressPrefixMiddleware:
    def __init__(self, application):
        self.application = application

    def __call__(self, environ, start_response):
        prefix = environ.get('HTTP_X_FORWARDED_PREFIX', '')
        ingress_path = ''
        if environ.get('REMOTE_ADDR') == '172.30.32.2' and prefix.startswith('/'):
            ingress_path = prefix.rstrip('/')
            environ['SCRIPT_NAME'] = ingress_path
            if environ.get('HTTP_ORIGIN') == 'null' and environ.get('HTTP_HOST'):
                scheme = environ.get('wsgi.url_scheme')
                if scheme in ('http', 'https'):
                    environ['HTTP_ORIGIN'] = f"{scheme}://{environ['HTTP_HOST']}"

        response = {}
        chunks = []

        def capture_start_response(status, headers, exc_info=None):
            response['status'] = status
            response['headers'] = headers
            response['exc_info'] = exc_info
            return chunks.append

        iterable = self.application(environ, capture_start_response)
        headers = []
        content_type = ''
        for name, value in response['headers']:
            if ingress_path and name.lower() == 'location' and value.startswith('/') and not value.startswith('//'):
                if value != ingress_path and not value.startswith(ingress_path + '/'):
                    value = ingress_path + value
            if name.lower() == 'content-type':
                content_type = value.lower()
            headers.append((name, value))

        if not content_type.startswith('text/html'):
            start_response(response['status'], headers, response['exc_info'])
            return iterable

        try:
            for chunk in iterable:
                chunks.append(chunk)
        finally:
            close = getattr(iterable, 'close', None)
            if close:
                close()

        body = b''.join(chunks)

        if ingress_path:
            static_prefix = f'="{ingress_path}/static/'.encode()
            body = body.replace(b'="/static/', static_prefix)
            static_prefix = f"='{ingress_path}/static/".encode()
            body = body.replace(b"='/static/", static_prefix)

        request_path = f"{ingress_path}{environ.get('PATH_INFO', '/') or '/'}"
        body = body.replace(b'href="?', f'href="{request_path}?'.encode())
        body = body.replace(b"href='?", f"href='{request_path}?".encode())

        headers = [(name, value) for name, value in headers if name.lower() != 'content-length']
        headers.append(('Content-Length', str(len(body))))
        start_response(response['status'], headers, response['exc_info'])
        return [body]