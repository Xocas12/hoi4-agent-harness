#!/bin/sh
# argv: how many busy loops, then a command to run beside them.
n=$1; shift
i=0; pids=""
while [ "$i" -lt "$n" ]; do
  python3 -c "
while True:
    pass" &
  pids="$pids $!"
  i=$((i + 1))
done
"$@"; rc=$?
kill $pids 2>/dev/null
exit $rc
