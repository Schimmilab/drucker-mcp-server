#!/bin/sh
set -e
cupsd
for i in $(seq 1 20); do lpstat -r >/dev/null 2>&1 && break; sleep 0.5; done
if ! lpstat -p ${QL_QUEUE:-QL-570} >/dev/null 2>&1; then
  lpadmin -p ${QL_QUEUE:-QL-570} -E -v parallel:/dev/usb/lp0 \
    -m ptouch:0/ppd/ptouch-driver/Brother-${QL_MODELL:-QL-570}-ptouch-ql.ppd \
    -D "Brother ${QL_MODELL:-QL-570}" -L "USB" -o printer-is-shared=true
fi
# Standardformat der Freigabe (Rolle wechseln -> QL_PAGESIZE anpassen, Namen siehe lpoptions -l)
lpadmin -p ${QL_QUEUE:-QL-570} -o PageSize=${QL_PAGESIZE:-62x29mm} -o MediaType=Labels
cupsenable ${QL_QUEUE:-QL-570}; cupsaccept ${QL_QUEUE:-QL-570}
exec python3 -u /app/app.py
