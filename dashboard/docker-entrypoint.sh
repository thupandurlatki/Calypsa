#!/bin/sh
set -eu

 : "${CALYPSA_API_UPSTREAM:?CALYPSA_API_UPSTREAM is required}"
case "$CALYPSA_API_UPSTREAM" in
    http://*|https://*) ;;
    *)
        echo "CALYPSA_API_UPSTREAM must be an http(s) URL." >&2
        exit 64
        ;;
esac
case "$CALYPSA_API_UPSTREAM" in
    *[!A-Za-z0-9._:/-]*)
        echo "CALYPSA_API_UPSTREAM contains unsupported characters." >&2
        exit 64
        ;;
esac

template=/etc/nginx/templates/default.conf.template
output=/etc/nginx/conf.d/default.conf
if [ ! -r "$template" ]; then
    echo "Dashboard Nginx template is missing or unreadable." >&2
    exit 1
fi

dns_resolver="$(awk '/^nameserver[[:space:]]+/ { print $2; exit }' /etc/resolv.conf)"
if [ -z "$dns_resolver" ]; then
    echo "No DNS resolver found in /etc/resolv.conf." >&2
    exit 1
fi
case "$dns_resolver" in
    *:*) dns_resolver="[$dns_resolver]" ;;
esac
export NGINX_DNS_RESOLVER="$dns_resolver"
envsubst '${CALYPSA_API_UPSTREAM} ${NGINX_DNS_RESOLVER}' < "$template" > "$output"
exec "$@"
