"""Only explicitly registered in-memory responses can satisfy a browser request."""
from tools.isolated import require_isolation

ORIGIN = 'https://forms.example.test'


class MockSite:
    def __init__(self):
        require_isolation()
        self.routes = {}
        self.blocked = []

    def on(self, method, path, handler):
        if method not in {'GET', 'POST'} or not path.startswith('/') or path.startswith('//'):
            raise ValueError('Expected a local fixture route')
        self.routes[method, ORIGIN + path] = handler

    async def attach(self, context):
        require_isolation()
        await context.set_offline(True)
        await context.route('**/*', self.respond)
        await context.route_web_socket('**/*', self.reject_socket)

    async def respond(self, route):
        request = route.request
        key = (request.method, request.url)
        handler = self.routes.get(key)
        if handler:
            await handler(route)
        else:
            self.blocked.append(key)
            await route.abort('blockedbyclient')

    async def reject_socket(self, connection):
        self.blocked.append(('WS', connection.url))
        await connection.close()
