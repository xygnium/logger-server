#!/bin/bash
#
# /etc/systemd/timesyncd.conf
# sudo systemctl restart systemd-timesyncd
#
# These commands show different parts of its status:
#
#  systemctl status systemd-timesyncd  - is the service running, plus recent log lines
#  timedatectl timesync-status         - sync details: server, poll interval, offset,
#                                        jitter, frequency in ppm
#  timedatectl status                  - overview: "System clock synchronized" and "NTP service"
#  journalctl -u systemd-timesyncd     - full log of sync events (add -f to follow, -b for this boot only)
#
#  timedatectl timesync-status is usually the most useful one. It shows
#  the current server, the poll interval, the last measured offset, jitter,
#  and the frequency already converted to ppm. 
#
#  For the raw values run timedatectl show-timesync --all.
#
#  sudo vim /etc/systemd/timesyncd.conf
#
#  Remove the # from NTP= and list one or more servers, separated by spaces:
#
#  [Time]
#  NTP=0.us.pool.ntp.org 1.us.pool.ntp.org 2.us.pool.ntp.org
#  FallbackNTP=ntp.ubuntu.com
#  PollIntervalMaxSec=256
#
#  Then apply the change and check it:
#
#  sudo systemctl restart systemd-timesyncd
#  timedatectl timesync-status
#
#  https://tdx.unc.edu/TDClient/33/Portal/KB/Article/262/The-Campus-Network-Time-Protocol-NTP-Servers
#
#  152.2.253.126   clock1.unc.edu
#
#  Every time a sync comes back clean, timesyncd doubles the time until the next one, starting from the
#  minimum (32 s):
# 
#  32 → 64 → 128 → 256 → 512 → ...
#
#  Before doubling, it asks one question: is the current interval still below the max? It doesn't check
#  whether the doubled value would go over the max.
#
# With PollIntervalMaxSec=256:                                                                               
#
#  ┌─────────┬───────────────────────────┬──────────────┐
#  │ Current │        Below 256?         │     Next     │
#  ├─────────┼───────────────────────────┼──────────────┤
#  │ 128     │ yes                       │ 256          │
#  ├─────────┼───────────────────────────┼──────────────┤
#  │ 256     │ no (256 is not below 256) │ stays at 256 │
#  └─────────┴───────────────────────────┴──────────────┘
#                                                                                                            
#  It stops at 256 s (4 min 16 s).
#


if [[ "$1" == "restart" ]]; then
    echo "Restarting service..."
    sudo systemctl restart systemd-timesyncd
fi

timedatectl timesync-status
timedatectl status

if [[ "$1" == "journal" ]]; then
    journalctl -u systemd-timesyncd --since "3 days ago"
fi
