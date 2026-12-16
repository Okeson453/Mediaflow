FROM ubuntu/squid:6.10-24.10_beta
COPY squid.conf /etc/squid/squid.conf
USER root
RUN mkdir -p /var/log/squid && chown -R proxy:proxy /var/log/squid
USER proxy
EXPOSE 3128
