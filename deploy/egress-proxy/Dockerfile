FROM debian:bookworm-slim
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends squid apache2-utils openssl ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && mkdir -p /run/secrets /var/log/squid /var/spool/squid \
 && chown -R proxy:proxy /var/log/squid /var/spool/squid
COPY deploy/egress-proxy/squid.conf /etc/squid/squid.conf
COPY deploy/egress-proxy/entrypoint.sh /usr/local/bin/egress-entrypoint
RUN chmod 0755 /usr/local/bin/egress-entrypoint
EXPOSE 3128 3129
ENTRYPOINT ["/usr/local/bin/egress-entrypoint"]
