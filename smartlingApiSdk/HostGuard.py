#!/usr/bin/python
# -*- coding: utf-8 -*-


""" Copyright 2012-2026 Smartling, Inc.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this work except in compliance with the License.
 * You may obtain a copy of the License in the LICENSE file, or at:
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
"""

""" Checks on the host HttpClient connects to.

By default only Smartling hosts are allowed: smartling.com, smartling.net and their subdomains,
given as a plain DNS name. With allowExternalHosts=True any public DNS name is allowed: it is
resolved once, every address it resolves to must be public, and the connection goes to that same
checked address with the original name used for TLS (SNI and certificate check) and the Host
header. There is no second lookup, so DNS rebinding cannot swap in an internal address.
"""

import functools
import http.client
import ipaddress
import re
import socket
import urllib.request
from urllib.error import URLError
from urllib.parse import urlsplit


class HostNotAllowed(Exception):
    pass


SMARTLING_DOMAINS = ('smartling.com', 'smartling.net')
INTERNAL_NAMES = ('localhost', 'metadata', 'instance-data')
INTERNAL_SUFFIXES = ('.localhost', '.internal', '.local', '.localdomain', '.home.arpa')

LABEL = re.compile(r'[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?')  # used with fullmatch: $ would accept a trailing newline
NUMERIC_LABEL = re.compile(r'0x[0-9a-f]*|[0-9]+')  # inet_aton() reads 127.1, 0x7f.0.0.1, 2130706433 as IPs

# Also checked through ipaddress properties below; listed explicitly because ipaddress has
# classified some of these ranges differently across Python releases
BLOCKED_NETWORKS = [ipaddress.ip_network(n) for n in (
    '0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '127.0.0.0/8', '169.254.0.0/16', '172.16.0.0/12',
    '192.0.0.0/24', '192.168.0.0/16', '198.18.0.0/15', '224.0.0.0/4', '240.0.0.0/4',
    '::/128', '::1/128', '64:ff9b:1::/48', 'fc00::/7', 'fe80::/10', 'fec0::/10', 'ff00::/8',
)]
NAT64 = ipaddress.ip_network('64:ff9b::/96')


def isSmartlingHost(name):
    return name in SMARTLING_DOMAINS or name.endswith(tuple('.' + d for d in SMARTLING_DOMAINS))


def checkHost(host, allowExternalHosts=False):
    """ returns the host as a lowercase DNS name without trailing dot, or raises HostNotAllowed """
    if not isinstance(host, str) or not host:
        raise HostNotAllowed('No host given: %r' % (host,))
    name = host.lower()
    if name.endswith('.'):
        name = name[:-1]
    labels = name.split('.')
    if len(name) > 253 or not all(LABEL.fullmatch(label) for label in labels):
        raise HostNotAllowed('Host must be a plain DNS name, without userinfo, port or path: %r' % host)
    if NUMERIC_LABEL.fullmatch(labels[-1]):
        raise HostNotAllowed('IP address is not allowed as host, use a DNS name: %r' % host)
    if isSmartlingHost(name):
        return name
    if not allowExternalHosts:
        raise HostNotAllowed('Only Smartling hosts are allowed, pass allowExternalHosts=True for others: %r' % host)
    if len(labels) < 2 or name in INTERNAL_NAMES or name.endswith(INTERNAL_SUFFIXES):
        raise HostNotAllowed('Internal host name is not allowed: %r' % host)
    return name


def checkUrl(url, host, uri):
    """ uri must be a path, so the URL built from it keeps the checked host """
    if not isinstance(uri, str) or not uri.startswith('/') or uri.startswith('//'):
        raise HostNotAllowed('uri must be a path starting with a single /: %r' % (uri,))
    parts = urlsplit(url)
    if parts.scheme not in ('https', 'http'):
        raise HostNotAllowed('Only https and http are allowed: %r' % url)
    if parts.hostname != host or parts.port is not None or parts.username is not None:
        raise HostNotAllowed('URL does not point to host %s: %r' % (host, url))
    return parts


def isPublicAddress(address):
    ip = ipaddress.ip_address(address.split('%', 1)[0])  # drop IPv6 scope id
    if ip.version == 6:
        embedded = ip.ipv4_mapped or ip.sixtofour
        if embedded is None and ip in NAT64:
            embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if embedded is not None:
            return isPublicAddress(str(embedded))
    if any(ip in network for network in BLOCKED_NETWORKS):
        return False
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
        return False
    return ip.is_global


def resolvePublicAddresses(host, port):
    """ one lookup; refuses the host if any address it resolves to is not public """
    try:
        addresses = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    except OSError as e:
        raise URLError(e)  # what urllib raises for a failed lookup in default mode
    if not addresses:
        raise HostNotAllowed('Host does not resolve: %s' % host)
    for family, type, proto, canonname, sockaddr in addresses:
        if not isPublicAddress(sockaddr[0]):
            raise HostNotAllowed('Host %s resolves to non-public address %s' % (host, sockaddr[0]))
    return addresses


def connectToAddresses(expectedHost, addresses, address, timeout=None, source_address=None):
    """ replaces socket.create_connection: connects to the checked addresses, never looks the name up again """
    if address[0] != expectedHost:
        raise HostNotAllowed('Connection to %s, but %s was checked' % (address[0], expectedHost))
    error = HostNotAllowed('No address to connect to for %s' % expectedHost)
    for family, type, proto, canonname, sockaddr in addresses:
        sock = None
        try:
            sock = socket.socket(family, type, proto)
            if isinstance(timeout, (int, float)):
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(sockaddr)
            return sock
        except OSError as e:
            error = e
            if sock is not None:
                sock.close()
    raise error


class PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host, expectedHost=None, addresses=(), **kw):
        http.client.HTTPConnection.__init__(self, host, **kw)
        self._create_connection = functools.partial(connectToAddresses, expectedHost, addresses)


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    """ TCP goes to a checked address; TLS SNI, certificate check and Host header use self.host """
    def __init__(self, host, expectedHost=None, addresses=(), **kw):
        http.client.HTTPSConnection.__init__(self, host, **kw)
        self._create_connection = functools.partial(connectToAddresses, expectedHost, addresses)


class PinnedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, host, addresses):
        urllib.request.HTTPHandler.__init__(self)
        self.connection = functools.partial(PinnedHTTPConnection, expectedHost=host, addresses=addresses)

    def http_open(self, req):
        return self.do_open(self.connection, req)


class PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, host, addresses, context=None):
        urllib.request.HTTPSHandler.__init__(self, context=context)
        self.connection = functools.partial(PinnedHTTPSConnection, expectedHost=host, addresses=addresses)

    def https_open(self, req):
        return self.do_open(self.connection, req, context=self._context)


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """ a 3xx response is returned to the caller as is: the request, with its Authorization header, never goes to another URL """
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None
