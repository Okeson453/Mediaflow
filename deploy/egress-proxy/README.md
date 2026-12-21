# MediaFlow authenticated egress gateway

Squid forward proxy for MediaFlow's external VPS and Railway API.

## Listeners

- Public TCP 3128: TLS-wrapped HTTP proxy. Exposed through Railway TCP proxy.
- Railway-private TCP 3129: plain HTTP proxy bound inside the Railway private network only. Facebook domains only; no public TCP proxy is created for this port.

The public listener requires Basic authentication and restricts destinations to the explicit allowlist in `squid.conf`: Facebook/CDN, Google APIs, YouTube media/API, DeepSeek, and Azure Blob Storage (Whisper model downloads). Other destinations are denied.

The private listener is unauthenticated but reachable only inside the Railway environment and is restricted to Facebook domains. Set the API service's `YTDLP_EGRESS_PROXY` to:

`http://mediaflow-egress-proxy.railway.internal:3129`

## Railway variables

Set these on the proxy service only:

- `PROXY_USERNAME`: alphanumeric username (letters, digits, dot, underscore, hyphen).
- `PROXY_PASSWORD`: random password, at least 24 characters.
- `PROXY_TLS_HOST`: public Railway TCP hostname.
- `PROXY_TLS_CERT_B64`: base64 PEM certificate with that hostname in SAN.
- `PROXY_TLS_KEY_B64`: base64 PEM private key matching the certificate.

## External VPS

The VPS connects to the public TLS endpoint through a local stunnel client. Bind the tunnel only to loopback (for example `127.0.0.1:3128`) and verify the Railway endpoint certificate using the pinned CA/certificate.

Set `YTDLP_EGRESS_PROXY`, `HTTP_PROXY`, and `HTTPS_PROXY` to the local HTTP proxy URL, not to the Railway TCP hostname. The VPS should never send proxy credentials over an unencrypted public connection.

The local HTTP proxy endpoint is reachable only from the VPS itself; stunnel encrypts the connection to Railway. Do not bind the local listener to `0.0.0.0`.
