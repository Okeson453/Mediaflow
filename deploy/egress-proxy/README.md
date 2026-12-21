# MediaFlow authenticated TLS egress proxy

Dedicated Railway Squid forward proxy for MediaFlow download workers.

## Runtime contract

- Listener: TCP 3128, TLS-wrapped HTTP proxy (HTTPS proxy URL).
- Authentication: HTTP Basic backed by a bcrypt password file.
- Only HTTP/HTTPS destinations are allowed; CONNECT is restricted to port 443.
- No anonymous access, open relay, disk cache, or unauthenticated listener.
- TLS certificate/key are supplied as base64 Railway variables after the Railway TCP endpoint is allocated.

## Railway variables

Set these on this service only:

- `PROXY_USERNAME`: alphanumeric username (letters, digits, dot, underscore, hyphen).
- `PROXY_PASSWORD`: random password, at least 24 characters.
- `PROXY_TLS_HOST`: hostname from the Railway TCP proxy endpoint.
- `PROXY_TLS_CERT_B64`: base64 PEM certificate with that hostname in SAN.
- `PROXY_TLS_KEY_B64`: base64 PEM private key matching the certificate.

The entrypoint creates a temporary self-signed certificate only for initial bootstrapping when certificate variables are absent. Replace it with the endpoint-matched certificate before sending real traffic.

## Client

Use an HTTPS proxy URL and install/trust the issuing certificate on the client:

`https://USERNAME:PASSWORD@TCP_HOST:TCP_PORT`

Never use an HTTP proxy URL for this listener. Railway TCP proxying is raw TCP forwarding; it does not add TLS itself.
