#!/usr/bin/python
# -*- coding: utf-8 -*-


""" Copyright 2012-2025 Smartling, Inc.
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

import sys
import ssl
import urllib.request
from urllib.error import HTTPError
from urllib.parse import urlencode

from .Constants import ReqMethod
from .Settings import Settings
from .MultipartPostHandler import MultipartPostHandler
from .HostGuard import HostNotAllowed, checkHost, checkUrl, resolvePublicAddresses
from .HostGuard import NoRedirectHandler, PinnedHTTPHandler, PinnedHTTPSHandler

isPython3 = sys.version_info[:2] >= (3,0)  # kept for modules that import it, the SDK needs Python 3


class HttpClient:
    """ Low-level HTTP client of the SDK.

    Never give it a host taken from a request or other caller input without allowExternalHosts=True.
    The host is checked on every request, also when set after construction (client.host = ...):
      - by default only Smartling hosts are allowed (smartling.com, smartling.net and their subdomains);
      - allowExternalHosts=True allows any public DNS name: the name is resolved once, every address
        must be public, and the connection goes to that checked address (no DNS rebinding);
        a proxy cannot be combined with it, because the proxy would resolve the name itself.
    Redirects are never followed: a 3xx response is returned to the caller.
    HostNotAllowed is raised before any network traffic when a check fails.
    """
    protocol = 'https://'

    def __init__(self, host, proxySettings=None, permanentHeaders={}, ignore_errors=False, allowExternalHosts=False):
        self.host = host
        self.allowExternalHosts = allowExternalHosts
        self.proxySettings = proxySettings
        self.permanentHeaders = permanentHeaders
        self.ignore_errors = ignore_errors
        self.list_brackets = True  # Add [] suffix to GET list keys in urls, like &hashcodes[]=abcd, required by Files API
        self.force_multipart = True

    def getHttpResponseAndStatus(self, method, uri, params, handler=None, extraHeaders={}, requestBody="", context=None):
        host = checkHost(self.host, self.allowExternalHosts)
        urlParts = checkUrl(self.protocol + host + uri, host, uri)
        opener = self.buildOpener(host, urlParts, handler, context)
        if handler:
            prarms = self.encodeListParams(params)
        else:
            params = self.encodeParametersAsString(params)

        headers = {"User-Agent": Settings.userAgent}
        for k, v in list(extraHeaders.items())+list(self.permanentHeaders.items()):
            headers[k] = v
        headers = self.setContentType(method, headers)

        url = self.protocol + host + uri
        if method in (ReqMethod.GET, ReqMethod.DELETE) and params:
            url += "?" + params
        req = urllib.request.Request(url, params, headers=headers)
        req.get_method = lambda: method

        try:
            if requestBody:
                response = opener.open(req, requestBody, timeout=Settings.requestTimeoutSeconds)
            else:
                if handler:
                    multipartHandler = MultipartPostHandler()
                    req = multipartHandler.http_request(req, self.force_multipart)
                else:
                    req.data = req.data.encode()
                response = opener.open(req, timeout=Settings.requestTimeoutSeconds)
        except HTTPError as e:
            response = e

        except Exception as e:
            reason = getattr(e, "reason", None)
            if isinstance(reason, ssl.SSLCertVerificationError):
                raise Exception("TLS certificate verification failed for %s: %s\n"
                                "If %s has a valid certificate, this Python may lack CA certificates: "
                                "pip install certifi, or on macOS run: "
                                "open /Applications/Python*/Install\\ Certificates.command" % (host, reason, host)) from e
            raise e

        if sys.version_info[:2] >= (2, 6):
            status_code = response.getcode()
        else:
            status_code = response.code

        headers = dict(response.info())

        response_data = response.read()
        if status_code not in [200, 202] and not self.ignore_errors:
            print("Non 200 response:%s   RequestId:%s   URL:%s   response:%s" %
                  (status_code, headers.get("X-SL-Requestid","Unknown"), url, response_data)
                 )
        return response_data, status_code, headers

    def buildOpener(self, host, urlParts, handler, context):
        """ a new opener per request: nothing is installed process-wide with urllib.request.install_opener """
        handlers = [NoRedirectHandler()]
        if self.allowExternalHosts:
            if self.proxySettings:
                raise HostNotAllowed('A proxy cannot be used with allowExternalHosts=True: the address could not be checked')
            port = urlParts.port or (443 if urlParts.scheme == 'https' else 80)
            addresses = resolvePublicAddresses(host, port)
            handlers += [urllib.request.ProxyHandler({}),  # no proxy from the environment either
                         PinnedHTTPHandler(host, addresses), PinnedHTTPSHandler(host, addresses, context=context)]
        else:
            if self.proxySettings:
                handlers.append(urllib.request.ProxyHandler({"https": self.proxyUrl()}))
            handlers.append(urllib.request.HTTPSHandler(context=context))
        if handler:
            handlers.append(handler)
        return urllib.request.build_opener(*handlers)

    def proxyUrl(self):
        if self.proxySettings.username:
            return 'http://%s:%s@%s:%s' % (self.proxySettings.username, self.proxySettings.passwd,
                                           self.proxySettings.host, self.proxySettings.port)
        return 'http://%s:%s' % (self.proxySettings.host, self.proxySettings.port)

    def encodeParametersAsString(self, params):
        #processes list parameters separately i.e. {key:[v1, v2]} is encoded as 'key[]=v1&key[]=v2'
        result = ""
        for k, v in list(params.items()):
            if type(v) == bool: params[k] = str(v).lower()
            if type(v) == type([]) or type(v) == type(()):
                del params[k]
                for single in v:
                    if len(result) > 0:
                        result += "&"
                    keyList = k
                    if self.list_brackets:
                        keyList += "[]"
                    dct = {keyList: single}
                    result += urlencode(dct)

        if params:
            if len(result) > 0:
                result += "&"

            result += urlencode(params)

        return result

    def encodeListParams(self, params):
        for k, v in list(params.items()):
            if type(v) == bool:
                params[k] = str(v).lower()
            if type(v) == type([]) or type(v) == type(()):
                del params[k]
                params[k + '[]'] = ",".join(v)
        return params

    def setContentType(self, method, headers):
        ct = "Content-Type"
        if method in (ReqMethod.POST, ReqMethod.PUT) and ct not in headers:
            headers[ct] = "application/x-www-form-urlencoded"
        return headers
