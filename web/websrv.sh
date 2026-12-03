#!/bin/bash
# Control websrv, the websrv systemd system service.
#   ./websrv.sh install     install or update the service, start it, start at
#                           boot (re-run after simple-websrv.py or the service file changes)
#   ./websrv.sh start       (re)start
#   ./websrv.sh stop        stop
#   ./websrv.sh uninstall   stop the service and remove it
#   ./websrv.sh status      running or not, and the last 20 lines of output
#   ./websrv.sh help        show this list
set -e
cd "$(dirname "$0")"
case "$1" in
install)
    sudo cp websrv.service /etc/systemd/system/
    sudo systemctl daemon-reload
    sudo systemctl enable websrv
    sudo systemctl restart websrv
    systemctl --no-pager status websrv
    ;;
start)
    sudo systemctl restart websrv
    systemctl --no-pager status websrv
    ;;
stop)
    sudo systemctl stop websrv
    echo "websrv stopped"
    ;;
uninstall)
    sudo systemctl disable --now websrv
    sudo rm -f /etc/systemd/system/websrv.service
    sudo systemctl daemon-reload
    echo "websrv uninstalled"
    ;;
status)
    systemctl --no-pager status websrv || true
    journalctl -u websrv -n 20 --no-pager
    ;;
help|-h|--help)
    sed -n '2,/^set -e/p' "$0" | grep '^#' | sed 's/^# \{0,1\}//'
    ;;
*)
    sed -n '2,/^set -e/p' "$0" | grep '^#' | sed 's/^# \{0,1\}//'
    exit 1
    ;;
esac
