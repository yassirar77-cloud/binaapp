// Loaded before `next start` (see package.json). Closes two holes that Next 14
// has when it is self-hosted and that are only fixed in Next 15. Remove this
// file once the app runs on Next 15.5.16 or newer.
//
// 1. GHSA-c4j6-fc7j-m34r: a crafted WebSocket upgrade makes the server send
//    requests to any address. The site has no WebSockets of its own (chat
//    connects straight to the backend), so upgrade handlers are never added
//    and Node treats such a request as an ordinary one.
// 2. GHSA-ggv3-7p47-pfv8: a chunked DELETE or OPTIONS request can smuggle a
//    second request through our rewrites. Browsers never send these.
const http = require('http');

const { on, emit } = http.Server.prototype;

http.Server.prototype.on = http.Server.prototype.addListener = function (event, listener) {
  return event === 'upgrade' ? this : on.call(this, event, listener);
};

http.Server.prototype.emit = function (event, req, res) {
  if (
    event === 'request' &&
    (req.method === 'DELETE' || req.method === 'OPTIONS') &&
    req.headers['transfer-encoding']
  ) {
    res.writeHead(400, { Connection: 'close' });
    res.end();
    return true;
  }
  return emit.apply(this, arguments);
};
