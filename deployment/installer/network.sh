#!/usr/bin/env bash
managed_proxy() { [[ $PROXY_MODE == letsencrypt || $PROXY_MODE == certificate ]]; }

valid_domain() {
    local part
    local -a labels
    [[ ${#1} -le 253 && $1 == *.* && $1 != *. && $1 != .* && $1 != *..* && $1 != *[!a-z0-9.-]* ]] || return 1
    IFS=. read -ra labels <<<"$1"
    for part in "${labels[@]}"; do
        [[ $part =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$ ]] || return 1
    done
    [[ ${labels[-1]} =~ [a-z] ]]
}

check_certificate() {
    local path
    command -v openssl >/dev/null || fatal "Install OpenSSL to validate your certificate."
    for path in "$CERT_FILE" "$KEY_FILE"; do
        [[ $path =~ ^/[-[:alnum:]_./+\ @()]+$ && -f $path && -r $path ]] ||
            fatal "Use absolute paths to readable PEM files."
    done
    openssl verify -partial_chain -trusted "$CERT_FILE" -verify_hostname "$DOMAIN" "$CERT_FILE" >/dev/null 2>&1 ||
        fatal "Check the certificate, expiry date and hostname."
    local cert_pub key_pub
    cert_pub=$(openssl x509 -in "$CERT_FILE" -noout -pubkey) || fatal "Invalid certificate."
    key_pub=$(openssl pkey -in "$KEY_FILE" -passin pass: -pubout 2>/dev/null) || fatal "Caddy needs a readable unencrypted PEM key."
    [[ -n $cert_pub && $cert_pub == "$key_pub" ]] || fatal "The key does not match the certificate."
}

configure_network() {
    local choice
    heading "4/5  Browser access and HTTPS"
    info "1  Local only. No public ports. SSH forwarding works for remote setup."
    info "2  I have an HTTPS reverse proxy. It handles certificates and forwards WebSockets."
    info "3  Set up Caddy with Let's Encrypt. Public DNS and TCP 80 + 443 required."
    info "4  Set up Caddy with my PEM certificate and key. TCP 443 for intended clients."
    while true; do
        ask "Choose access" 1 choice
        case $choice in
            1) PROXY_MODE=local ;;
            2) PROXY_MODE=external ;;
            3) PROXY_MODE=letsencrypt ;;
            4) PROXY_MODE=certificate ;;
            *) info "Choose 1, 2, 3 or 4."; continue ;;
        esac
        break
    done
    while true; do
        ask "Local web port on 127.0.0.1" "$WEB_PORT" WEB_PORT
        if [[ $WEB_PORT =~ ^[1-9][0-9]{0,4}$ && $WEB_PORT -le 65535 ]]; then
            if [[ $PROXY_MODE == local || ( $WEB_PORT != 80 && $WEB_PORT != 443 ) ]]; then break; fi
        fi
        info "Choose a port from 1 to 65535. Keep 80 and 443 free for the proxy."
        WEB_PORT=3000
    done
    if [[ $PROXY_MODE != local ]]; then
        while true; do
            ask "Streamarr hostname without https:// or a path" "" DOMAIN
            DOMAIN=${DOMAIN,,}
            if valid_domain "$DOMAIN"; then break; fi
            info "Enter a DNS name such as media.example.org."
        done
    fi
    if [[ $PROXY_MODE == certificate ]]; then
        info "Enter local paths only. Never paste key contents. Renew these files yourself."
        ask "Full certificate chain (PEM file)" "" CERT_FILE
        ask "Private key (PEM file)" "" KEY_FILE
        check_certificate
    fi
}

connection_info() {
    case $PROXY_MODE in
        local) info "Local only. No inbound Internet ports required." ;;
        external)
            info "Terminate HTTPS on your proxy (TCP 443). Forward HTTP and WebSockets to http://127.0.0.1:$WEB_PORT."
            info "The proxy must reach this host's loopback interface. Keep your own certificate and renewal settings."
            ;;
        letsencrypt)
            info "Docker will publish TCP 80 and 443 on all interfaces. Allow inbound TCP 80 for HTTP-01 and 443 for HTTPS."
            info "Point public DNS A/AAAA for $DOMAIN at this host. Forward both ports if behind NAT."
            info "Caddy will request and renew a public certificate for $DOMAIN from Let's Encrypt."
            ;;
        certificate)
            info "Docker will publish TCP 443 on all interfaces. Restrict access to your intended clients."
            info "Caddy reads your certificate and key through read-only file mounts. You handle renewal."
            ;;
    esac
    info "Keep TCP $WEB_PORT, the APIs, PostgreSQL and Redis private. No router rules are changed."
    info "Image pulls and certificate requests need outbound HTTPS (TCP 443) and working DNS."
    if $GAMING; then
        info "Direct games use dynamic WebRTC UDP ports on this host. Allow trusted LAN clients or use a TURN relay."
        info "Default STUN needs outbound UDP 19302. A custom TURN server needs its own listener and relay range."
        info "See https://streamarr.luebke.dev/getting-started/installation/#udp-ports-for-gaming"
        info "Do not forward the Coordinator management port (TCP 8009) to the Internet."
    fi
}

# One existing Caddy process, with a separate listener for the operator's
# domain. The Link tunnel still enters on its private, restricted port 443.
write_proxy() {
    cat <<EOF
  frontend:
    volumes:
      - ${STATE_ROOT}/proxy-runtime:/run/streamarr-proxy:rw,z
    configs:
      - source: https-upstream
        target: /etc/nginx/streamarr/https.conf
  link-gateway:
    configs:
      - source: https-site
        target: /etc/caddy/streamarr/https.caddy
    ports:
      - "443:8443"
EOF
    if [[ $PROXY_MODE == letsencrypt ]]; then printf '      - "80:80"\n'; fi
    printf "    volumes:\n      - '%s/proxy-runtime:/run/streamarr-proxy:ro,z'\n" "$STATE_ROOT"
    if [[ $PROXY_MODE == certificate ]]; then
        printf '%s' "${volumes[link-gateway]}"
    fi
    cat <<EOF
configs:
  https-upstream:
    content: |
      listen unix:/run/streamarr-proxy/site.sock;
      set_real_ip_from unix:;
      real_ip_header X-Forwarded-For;
  https-site:
    content: |
      https://$DOMAIN:8443 {
          reverse_proxy unix//run/streamarr-proxy/site.sock {
              header_up -Forwarded
              header_up -X-Real-IP
              header_up -X-Streamarr-Remote
          }
EOF
    if [[ $PROXY_MODE == letsencrypt ]]; then
        cat <<EOF
          tls {
              issuer acme {
                  disable_tlsalpn_challenge
              }
          }
      }
      http://$DOMAIN {
          redir https://$DOMAIN{uri} 308
      }
EOF
    else
        printf '          tls /run/streamarr-cert.pem /run/streamarr-key.pem\n      }\n'
    fi
}
