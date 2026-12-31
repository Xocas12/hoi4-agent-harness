#!/bin/sh
# argv: rounds, busy loops, the test file to run as tests/test_471_platform_overlay.py.
# The whole file as the suite runs it, <rounds> times. Fails when a round fails.
rounds=$1; busy=$2; file=$3
cp tests/test_471_platform_overlay.py /tmp/kept_test_471.py
if [ "$file" != tests/test_471_platform_overlay.py ]; then cp "$file" tests/test_471_platform_overlay.py; fi
i=0; pids=""
while [ "$i" -lt "$busy" ]; do
  python3 -c "
while True:
    pass" &
  pids="$pids $!"
  i=$((i + 1))
done
n=0; ok=0; bad=0; warned=0
while [ "$n" -lt "$rounds" ]; do
  n=$((n + 1))
  pytest -q -p no:cacheprovider tests/test_471_platform_overlay.py > /tmp/whole.txt 2>&1
  if [ $? -eq 0 ]; then ok=$((ok + 1)); else
    bad=$((bad + 1))
    grep -E "^(FAILED|ERROR) " /tmp/whole.txt | cut -c1-600
    grep -E "^E  " /tmp/whole.txt | cut -c1-600 | head -6
  fi
  if grep -q "refused [0-9]* connections" /tmp/whole.txt; then
    warned=$((warned + 1))
    grep -E "refused [0-9]* connections" /tmp/whole.txt | cut -c1-700 | head -3
  fi
  echo "whole file ($file, $busy busy loops), round $n: $(tail -1 /tmp/whole.txt)"
done
kill $pids 2>/dev/null
cp /tmp/kept_test_471.py tests/test_471_platform_overlay.py
echo "END whole file ($file, $busy busy loops): $ok of $rounds rounds passed, $bad failed, $warned with a warning of a refused connection"
[ "$bad" -eq 0 ]
