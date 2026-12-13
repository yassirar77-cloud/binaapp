/* BinaApp chat access helper.
 *
 * Added to published pages by the page server. The chat built into a page
 * talks to the BinaApp API with plain fetch() and WebSocket calls. This
 * helper keeps the conversation pass the API hands out when a chat starts
 * and shows it again on later chat requests, so pages published at any
 * time behave the same way without being published again.
 *
 * When the API refuses a photo sent in the chat, it also shows the API's
 * reason (for example the accepted formats), which pages published
 * earlier do not show themselves.
 *
 * It only looks at chat requests to the BinaApp API. Every other request,
 * and any chat request it cannot handle, goes through untouched.
 */
(function () {
  'use strict';
  if (typeof window === 'undefined' || window.__binaappChatAccess) return;
  window.__binaappChatAccess = true;

  var STORE_KEY = 'binaapp_chat_access';
  var KEEP = 4;
  var CHAT_PATH = /\/api(?:\/v1)?\/chat\//;
  var ISSUER_PATH = /\/api(?:\/v1)?\/chat\/conversations(?:\/create|\/[0-9a-fA-F-]{36})?\/?(?:\?.*)?$/;
  var SOCKET_PATH = /\/api(?:\/v1)?\/chat\/ws\//;
  var PASS_SHAPE = /^v1\.\d{1,12}\.[A-Za-z0-9_-]{20,80}$/;
  var UPLOAD_PATH = /\/api(?:\/v1)?\/chat\/(?:chat\/)?messages\/upload-(?:image|payment)\/?$/;
  var REFUSED = { 400: true, 413: true, 415: true, 429: true };

  var apiHosts = {};
  function allowHost(url) {
    try {
      var host = new URL(url, window.location.href).host;
      if (host) apiHosts[host] = true;
    } catch (e) {}
  }
  allowHost(window.location.href);
  var script = document.currentScript;
  var declared = (script && script.getAttribute('data-api')) || '';
  declared.split(',').forEach(function (entry) {
    if (entry) allowHost(entry.trim());
  });

  var memory = [];

  function readStore() {
    try {
      var saved = JSON.parse(window.localStorage.getItem(STORE_KEY) || '[]');
      if (Array.isArray(saved)) {
        return saved.filter(function (token) {
          return typeof token === 'string' && PASS_SHAPE.test(token);
        }).slice(0, KEEP);
      }
    } catch (e) {}
    return memory.slice(0, KEEP);
  }

  function remember(token) {
    if (typeof token !== 'string' || !PASS_SHAPE.test(token)) return;
    var passes = readStore().filter(function (kept) { return kept !== token; });
    passes.unshift(token);
    passes = passes.slice(0, KEEP);
    memory = passes;
    try {
      window.localStorage.setItem(STORE_KEY, JSON.stringify(passes));
    } catch (e) {}
  }

  function parsed(url) {
    try {
      var target = new URL(String(url), window.location.href);
      var host = target.host;
      var isApi = apiHosts[host] === true;
      return { isApi: isApi, path: target.pathname, protocol: target.protocol };
    } catch (e) {
      return { isApi: false, path: '', protocol: '' };
    }
  }

  function hasAuthorization(headers) {
    if (!headers) return false;
    try {
      if (typeof Headers !== 'undefined' && headers instanceof Headers) {
        return headers.has('Authorization');
      }
      if (Array.isArray(headers)) {
        return headers.some(function (pair) {
          return pair && String(pair[0]).toLowerCase() === 'authorization';
        });
      }
      return Object.keys(headers).some(function (name) {
        return name.toLowerCase() === 'authorization';
      });
    } catch (e) {
      return true;
    }
  }

  function withPass(init, passes) {
    var next = {};
    var source = init || {};
    Object.keys(source).forEach(function (key) { next[key] = source[key]; });
    var value = 'Conversation ' + passes.join(',');
    var headers = source.headers;
    if (typeof Headers !== 'undefined' && headers instanceof Headers) {
      var copy = new Headers(headers);
      copy.set('Authorization', value);
      next.headers = copy;
    } else if (Array.isArray(headers)) {
      next.headers = headers.concat([['Authorization', value]]);
    } else {
      var plain = {};
      Object.keys(headers || {}).forEach(function (name) { plain[name] = headers[name]; });
      plain['Authorization'] = value;
      next.headers = plain;
    }
    return next;
  }

  // Why the API refused a photo, shown as plain text in the page's chat
  // (or in a message box on pages whose chat cannot be reached).
  function showRefusal(response) {
    try {
      if (!response || response.ok || !REFUSED[response.status]) return;
      if (typeof response.clone !== 'function') return;
      response.clone().json().then(function (body) {
        var reason = body && typeof body.detail === 'string' ? body.detail : '';
        reason = reason.replace(/[<>]/g, '').slice(0, 200);
        if (!reason) return;
        if (typeof window.addSystemMessage === 'function') window.addSystemMessage(reason);
        else if (typeof window.alert === 'function') window.alert(reason);
      }, function () {});
    } catch (e) {}
  }

  var nativeFetch = window.fetch;
  if (typeof nativeFetch === 'function') {
    window.fetch = function (input, init) {
      var target = null;
      var args = arguments;
      try {
        if (typeof input === 'string' || (typeof URL !== 'undefined' && input instanceof URL)) {
          var seen = parsed(input);
          if (seen.isApi && seen.protocol === 'https:' && CHAT_PATH.test(seen.path)) {
            target = seen;
            var passes = readStore();
            if (passes.length && !hasAuthorization(init && init.headers)) {
              args = [input, withPass(init, passes)];
            }
          }
        }
      } catch (e) {
        target = null;
        args = arguments;
      }

      var pending = nativeFetch.apply(this, args);
      if (target && UPLOAD_PATH.test(target.path)) pending.then(showRefusal, function () {});
      if (!target || !ISSUER_PATH.test(target.path)) return pending;

      // Read the pass out of a copy of the answer before the page sees it,
      // so the page's very next chat request can already carry it.
      return pending.then(function (response) {
        try {
          if (!response || !response.ok || typeof response.clone !== 'function') return response;
          return response.clone().json().then(function (body) {
            if (body && typeof body === 'object') remember(body.conversation_token);
            return response;
          }, function () {
            return response;
          });
        } catch (e) {
          return response;
        }
      });
    };
  }

  var NativeSocket = window.WebSocket;
  if (typeof NativeSocket === 'function') {
    var PatchedSocket = function (url, protocols) {
      var socket = arguments.length > 1 ? new NativeSocket(url, protocols) : new NativeSocket(url);
      try {
        var seen = parsed(url);
        if (seen.isApi && seen.protocol === 'wss:' && SOCKET_PATH.test(seen.path)) {
          socket.addEventListener('open', function () {
            try {
              var passes = readStore();
              if (passes.length) socket.send(JSON.stringify({ type: 'auth', access: passes }));
            } catch (e) {}
          });
        }
      } catch (e) {}
      return socket;
    };
    PatchedSocket.prototype = NativeSocket.prototype;
    ['CONNECTING', 'OPEN', 'CLOSING', 'CLOSED'].forEach(function (name) {
      try { PatchedSocket[name] = NativeSocket[name]; } catch (e) {}
    });
    window.WebSocket = PatchedSocket;
  }
})();
