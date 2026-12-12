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

""" HttpClient host and redirect guard (RPS-11426).

Requests go through the real urllib/http.client stack to a local HTTP server. Only DNS and
routing are faked: FakeNetwork answers lookups from a table, records every lookup and every
address the client connects to, and sends all TCP connections to the local server.
"""

import os
import socket
import ssl
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock
from urllib.error import URLError

lib_path = os.path.abspath('../')
sys.path.append(lib_path)

from smartlingApiSdk.HttpClient import HttpClient, HostNotAllowed
from smartlingApiSdk.MultipartPostHandler import MultipartPostHandler
from smartlingApiSdk.ProxySettings import ProxySettings
from nose.tools import assert_equal, assert_raises

PUBLIC_IP = '93.184.216.34'
OTHER_PUBLIC_IP = '93.184.216.35'
SECRET = 'Bearer secret-token'

REAL_SOCKET = socket.socket


class Recorder(BaseHTTPRequestHandler):
    def do_GET(self):
        length = int(self.headers.get('Content-Length') or 0)
        self.server.requests.append({
            'method': self.command,
            'path': self.path,
            'host': self.headers.get('Host'),
            'authorization': self.headers.get('Authorization'),
            'body': self.rfile.read(length) if length else b'',
        })
        replies = self.server.replies
        status, headers, payload = replies.pop(0) if len(replies) > 1 else replies[0]
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_POST = do_GET

    def log_message(self, *args):
        pass


OK_REPLY = (200, {'Content-Type': 'application/json'}, b'{"response":{"code":"SUCCESS","data":{}}}')


def redirectTo(location):
    return (302, {'Location': location, 'Content-Type': 'text/plain'}, b'moved')


class FakeNetwork(object):
    """ dns: {host: [answer, answer, ...]}, one answer (list of IPs) per lookup, the last one repeats """

    def __init__(self, dns=None, replies=None):
        self.dns = dict((k, list(v)) for k, v in (dns or {}).items())
        self.lookups = []
        self.connects = []
        self.server = HTTPServer(('127.0.0.1', 0), Recorder)
        self.server.requests = []
        self.server.replies = list(replies or [OK_REPLY])
        self.requests = self.server.requests

    def getaddrinfo(self, host, port, family=0, type=0, proto=0, flags=0):
        self.lookups.append(host)
        if host not in self.dns:
            raise socket.gaierror(socket.EAI_NONAME, 'unknown host in test: %s' % host)
        answers = self.dns[host]
        ips = answers.pop(0) if len(answers) > 1 else answers[0]
        result = []
        for ip in ips:
            if ':' in ip:
                result.append((socket.AF_INET6, socket.SOCK_STREAM, 6, '', (ip, port, 0, 0)))
            else:
                result.append((socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, port)))
        return result

    def __enter__(self):
        net = self
        port = self.server.server_address[1]

        class RoutedSocket(REAL_SOCKET):
            def __init__(self, family=-1, type=-1, proto=-1, fileno=None):
                if fileno is None:  # client socket: always IPv4 TCP to the local server
                    family, type, proto = socket.AF_INET, socket.SOCK_STREAM, 0
                REAL_SOCKET.__init__(self, family, type, proto, fileno)

            def connect(self, address):
                net.connects.append(tuple(address[:2]))
                REAL_SOCKET.connect(self, ('127.0.0.1', port))

        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01})
        self.thread.daemon = True
        self.thread.start()
        self.patches = [
            mock.patch.object(socket, 'getaddrinfo', self.getaddrinfo),
            mock.patch.object(socket, 'socket', RoutedSocket),
            mock.patch.dict(os.environ, {'no_proxy': '*'}),
        ]
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self.patches):
            p.stop()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


def client(host, **kw):
    c = HttpClient(host, **kw)
    c.protocol = 'http://'  # local test server speaks plain HTTP; the guard is the same for https
    return c


def assertRejectedBeforeNetwork(host, uri='/x', clientArgs=None):
    with FakeNetwork() as net:
        assert_raises(HostNotAllowed, client(host, **(clientArgs or {})).getHttpResponseAndStatus, 'GET', uri, {})
        assert_equal(net.lookups, [], 'no DNS lookup for %r' % host)
        assert_equal(net.connects, [], 'no connection for %r' % host)


def assertReachesServer(host, dns, **kw):
    with FakeNetwork(dns=dns) as net:
        data, code, headers = client(host, **kw).getHttpResponseAndStatus('GET', '/x', {})
        assert_equal(code, 200, 'request for %r' % host)
        assert_equal(len(net.requests), 1)
        return net


class test_HttpClient_hosts(object):
    """ Default mode: only Smartling hosts, given as a plain DNS name """

    def test_rejects_non_smartling_and_malformed_hosts(self):
        for host in [
            None, '', 'evil.com', 'evilsmartling.com', 'smartling.com.evil.com', 'api.smartling.com.evil.com',
            'api.smartling.co', 'user@api.smartling.com', 'api.smartling.com@evil.com', 'user:pass@api.smartling.com',
            'api.smartling.com:443', 'api.smartling.com:8443', '127.0.0.1', '10.0.0.1', '[::1]', '::1',
            'api.smartling.com/x', 'api.smartling.com\\@evil.com', 'api.smartling.com?x', 'api.smartling.com#x',
            'api smartling.com', ' api.smartling.com', 'api.smartling.com..', '.smartling.com', 'api..smartling.com',
            'api.smartling.com%2f', 'Api.Smartling.Com.Evil.Com', 'api.smartling.com\n', 'api.smartling.com\r\n',
        ]:
            yield assertRejectedBeforeNetwork, host

    def test_accepts_smartling_hosts_including_mixed_case_and_trailing_dot(self):
        for host in ['api.smartling.com', 'API.Smartling.COM', 'api.smartling.com.', 'api.stg.smartling.net',
                     'stg-gdn3.sl.smartling.com', 'smartling.com']:
            yield assertReachesServer, host, {host.lower().rstrip('.'): [[PUBLIC_IP]]}

    def test_smartling_host_may_resolve_to_internal_address(self):
        # gdn-crawler talks to an internal GDN load balancer by its smartling.com name
        net = assertReachesServer('stg-gdn3.sl.smartling.com', {'stg-gdn3.sl.smartling.com': [['10.1.2.3']]})
        assert_equal(net.connects, [('10.1.2.3', 80)])

    def test_host_set_after_construction_is_checked(self):
        # consumers create HttpClient(None) and assign .host later
        c = client(None)
        c.host = 'evil.com'
        with FakeNetwork() as net:
            assert_raises(HostNotAllowed, c.getHttpResponseAndStatus, 'POST', '/x', {}, requestBody=b'{}')
            assert_equal(net.connects, [])

    def test_rejects_non_http_scheme(self):
        for protocol in ['file://', 'ftp://', 'data://']:
            yield self.checkSchemeRejected, protocol

    def checkSchemeRejected(self, protocol):
        c = client('api.smartling.com')
        c.protocol = protocol
        with FakeNetwork() as net:
            assert_raises(HostNotAllowed, c.getHttpResponseAndStatus, 'GET', '/etc/hosts', {})
            assert_equal(net.connects, [])

    def test_rejects_uri_that_changes_the_host(self):
        for uri in ['//evil.com/x', '@evil.com/x', 'x', '', '.evil.com/x', ':8080/x']:
            yield assertRejectedBeforeNetwork, 'api.smartling.com', uri


class test_HttpClient_external_hosts(object):
    """ allowExternalHosts=True: any public DNS name, resolved once and pinned """

    def test_rejects_ip_literals_userinfo_ports_and_internal_names(self):
        for host in [
            PUBLIC_IP, '127.0.0.1', '127.1', '2130706433', '0x7f.0.0.1', '0177.0.0.1', '::1', '[2606:2800::1]',
            'user@customer.example.com', 'customer.example.com:8080', 'localhost', 'foo.localhost', 'metadata',
            'metadata.google.internal', 'instance-data.ec2.internal', 'printer.local', 'intranet',
            'customer.example.com\n',
        ]:
            yield assertRejectedBeforeNetwork, host, '/x', {'allowExternalHosts': True}

    def test_rejects_hosts_resolving_to_non_public_addresses(self):
        for ip in [
            '127.0.0.1', '10.1.2.3', '172.16.0.1', '172.31.255.254', '192.168.0.1', '169.254.169.254',
            '169.254.170.2', '100.64.0.1', '100.127.255.254', '0.0.0.0', '224.0.0.1', '255.255.255.255',
            '::1', '::', 'fc00::1', 'fd00:ec2::254', 'fe80::1', '::ffff:10.0.0.1', '::ffff:169.254.169.254',
            '64:ff9b::a9fe:a9fe', '2002:a00:1::1', '::a00:1', 'ff02::1',
        ]:
            yield self.checkResolvedAddressRejected, [ip]
        yield self.checkResolvedAddressRejected, [PUBLIC_IP, '10.0.0.1']  # one bad answer is enough

    def checkResolvedAddressRejected(self, ips):
        with FakeNetwork(dns={'customer.example.com': [ips]}) as net:
            c = client('customer.example.com', allowExternalHosts=True)
            assert_raises(HostNotAllowed, c.getHttpResponseAndStatus, 'GET', '/x', {})
            assert_equal(net.connects, [], 'no connection for %r' % ips)

    def test_connects_to_public_address_with_original_host_header(self):
        for ip in [PUBLIC_IP, '2606:2800:220:1:248:1893:25c8:1946']:
            yield self.checkPublicAddressUsed, ip

    def checkPublicAddressUsed(self, ip):
        net = assertReachesServer('customer.example.com', {'customer.example.com': [[ip]]}, allowExternalHosts=True)
        assert_equal(net.connects, [(ip, 80)])
        assert_equal(net.requests[0]['host'], 'customer.example.com')

    def test_dns_rebinding_second_answer_is_never_used(self):
        dns = {'customer.example.com': [[PUBLIC_IP], ['127.0.0.1']]}
        net = assertReachesServer('customer.example.com', dns, allowExternalHosts=True)
        assert_equal(net.lookups, ['customer.example.com'])
        assert_equal(net.connects, [(PUBLIC_IP, 80)])

    def test_unresolvable_host_raises_urlerror_like_default_mode(self):
        for clientArgs in [{}, {'allowExternalHosts': True}]:
            yield self.checkUnresolvableRaisesURLError, clientArgs

    def checkUnresolvableRaisesURLError(self, clientArgs):
        with FakeNetwork() as net:
            assert_raises(URLError, client('nowhere.smartling.com', **clientArgs).getHttpResponseAndStatus, 'GET', '/x', {})
            assert_equal(net.connects, [])

    def test_environment_proxy_is_bypassed_for_the_checked_address(self):
        dns = {'customer.example.com': [[PUBLIC_IP]], 'proxy.example.com': [[OTHER_PUBLIC_IP]]}
        proxyEnv = {'http_proxy': 'http://proxy.example.com:3128', 'https_proxy': 'http://proxy.example.com:3128', 'no_proxy': ''}
        with FakeNetwork(dns=dns) as net:
            with mock.patch.dict(os.environ, proxyEnv):
                data, code, headers = client('customer.example.com', allowExternalHosts=True).getHttpResponseAndStatus('GET', '/x', {})
            assert_equal(code, 200)
            assert_equal(net.connects, [(PUBLIC_IP, 80)])

    def test_proxy_is_refused_because_the_address_cannot_be_pinned(self):
        proxy = ProxySettings(None, None, 'proxy.example.com', 3128)
        with FakeNetwork(dns={'customer.example.com': [[PUBLIC_IP]]}) as net:
            c = client('customer.example.com', proxySettings=proxy, allowExternalHosts=True)
            assert_raises(HostNotAllowed, c.getHttpResponseAndStatus, 'GET', '/x', {})
            assert_equal(net.connects, [])


class test_HttpClient_redirects(object):
    """ Redirects are returned to the caller, never followed """

    def test_redirect_to_other_host_is_not_followed(self):
        calls = [
            ('GET', {}, {}),
            ('POST', {'requestBody': b'{"a":1}', 'context': ssl.create_default_context()}, {}),  # consumers' call shape
            ('POST', {'handler': MultipartPostHandler}, {}),
            ('GET', {}, {'allowExternalHosts': True}),
        ]
        for method, callArgs, clientArgs in calls:
            yield self.checkRedirectNotFollowed, 'http://evil.example.com/steal', method, callArgs, clientArgs

    def test_redirect_to_same_host_is_not_followed(self):
        return self.checkRedirectNotFollowed('/other', 'GET', {}, {})

    def checkRedirectNotFollowed(self, location, method, callArgs, clientArgs):
        dns = {'api.smartling.com': [[PUBLIC_IP]], 'evil.example.com': [[OTHER_PUBLIC_IP]]}
        replies = [redirectTo(location), OK_REPLY]
        with FakeNetwork(dns=dns, replies=replies) as net:
            c = client('api.smartling.com', **clientArgs)
            data, code, headers = c.getHttpResponseAndStatus(method, '/x', {'a': 'b'},
                                                             extraHeaders={'Authorization': SECRET}, **callArgs)
            assert_equal(code, 302)
            assert_equal(headers.get('Location'), location)
            assert_equal([(r['host'], r['authorization']) for r in net.requests], [('api.smartling.com', SECRET)])
            assert_equal(net.connects, [(PUBLIC_IP, 80)])


class RefusingContext(ssl.SSLContext):
    """ A verifying context that records each handshake it is asked for, then fails it as a bad certificate does """

    def wrap_socket(self, sock, server_hostname=None, **kw):
        self.handshakes.append(server_hostname)
        raise ssl.SSLCertVerificationError(1, '[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: test')


def refusingContext():
    context = RefusingContext(ssl.PROTOCOL_TLS_CLIENT)
    context.handshakes = []
    return context


class test_HttpClient_tls(object):
    """ The caller's TLS context verifies the client's host, not a Host header, before anything is sent """

    def test_callers_context_verifies_the_client_host(self):
        for host, clientArgs in [('api.smartling.com', {}), ('customer.example.com', {'allowExternalHosts': True})]:
            yield self.checkCallersContextVerifiesHost, host, clientArgs

    def checkCallersContextVerifiesHost(self, host, clientArgs):
        context = refusingContext()
        with FakeNetwork(dns={host: [[PUBLIC_IP]]}) as net:
            c = HttpClient(host, **clientArgs)
            assert_raises(Exception, c.getHttpResponseAndStatus, 'POST', '/x', {}, requestBody=b'{}', context=context,
                          extraHeaders={'Host': 'evil.example.com', 'Authorization': SECRET})
            assert_equal(context.handshakes, [host])
            assert_equal(net.connects, [(PUBLIC_IP, 443)])
            assert_equal(net.requests, [])

    def test_certificate_failure_names_the_host_and_reason(self):
        with FakeNetwork(dns={'api.smartling.com': [[PUBLIC_IP]]}):
            try:
                HttpClient('api.smartling.com').getHttpResponseAndStatus('GET', '/x', {}, context=refusingContext())
            except Exception as e:
                error = e
        assert 'api.smartling.com' in str(error), str(error)
        assert 'CERTIFICATE_VERIFY_FAILED' in str(error), str(error)
        assert isinstance(error.__cause__, URLError), repr(error.__cause__)
        assert isinstance(error.__cause__.reason, ssl.SSLCertVerificationError), repr(error.__cause__.reason)
