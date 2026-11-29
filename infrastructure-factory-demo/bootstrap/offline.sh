#!/usr/bin/env bash
# Simulate the venue without internet, for rehearsals: the kind node (and every
# pod in it) may only reach private and cluster addresses and this Mac (Ollama),
# nothing on the internet. The developer agent gets the same treatment from
# agents/developer/run.sh when OFFLINE=1 (macOS sandbox: localhost only).
# The real test stays Wi-Fi off; this one can run while you keep your network.
#   bootstrap/offline.sh on | off | status
. "$(dirname "$0")/lib.sh"
node="$CLUSTER_NAME-control-plane"
nexec() { docker exec "$node" "$@"; }
chain=FACTORY-OFFLINE

case "${1:-status}" in
  on)
    nexec iptables -N "$chain" 2>/dev/null || nexec iptables -F "$chain"
    # Private and cluster ranges, OrbStack's host address (0.250.250.254) and
    # its NAT64/DNS range, loopback and link-local stay reachable.
    for net in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 127.0.0.0/8 169.254.0.0/16 \
               198.18.0.0/15 0.250.250.0/24; do
      nexec iptables -A "$chain" -d "$net" -j RETURN
    done
    # TCP gets a reset, like a connection whose network is gone: an ICMP error
    # alone is ignored by established connections, which then hang for minutes.
    nexec iptables -A "$chain" -p tcp -j REJECT --reject-with tcp-reset
    nexec iptables -A "$chain" -j REJECT
    for hook in OUTPUT FORWARD; do
      nexec iptables -C "$hook" -j "$chain" 2>/dev/null || nexec iptables -I "$hook" 1 -j "$chain"
    done
    # IPv6: nothing outside the node's own addresses.
    nexec ip6tables -N "$chain" 2>/dev/null || nexec ip6tables -F "$chain"
    nexec ip6tables -A "$chain" -d ::1/128 -j RETURN
    nexec ip6tables -A "$chain" -d fc00::/7 -j RETURN
    nexec ip6tables -A "$chain" -d fe80::/10 -j RETURN
    nexec ip6tables -A "$chain" -p tcp -j REJECT --reject-with tcp-reset
    nexec ip6tables -A "$chain" -j REJECT
    for hook in OUTPUT FORWARD; do
      nexec ip6tables -C "$hook" -j "$chain" 2>/dev/null || nexec ip6tables -I "$hook" 1 -j "$chain"
    done
    ok "offline: the cluster can no longer reach the internet (bootstrap/offline.sh off to undo)"
    ;;
  off)
    for tool in iptables ip6tables; do
      for hook in OUTPUT FORWARD; do
        while nexec "$tool" -D "$hook" -j "$chain" 2>/dev/null; do :; done
      done
      nexec "$tool" -F "$chain" 2>/dev/null || true
      nexec "$tool" -X "$chain" 2>/dev/null || true
    done
    ok "online: the cluster reaches the internet again"
    ;;
  status)
    if nexec iptables -C OUTPUT -j "$chain" 2>/dev/null; then echo "offline (simulated)"; else echo "online"; fi
    ;;
  *) die "usage: $0 on | off | status" ;;
esac
