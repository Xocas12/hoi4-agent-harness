#!/bin/sh
# A/B of the X11 fixture's hand-over with the start of openbox held back on purpose (#1327).
# Usage: ab.sh <old test file> <new test file> <rounds> <delay> [<delay> ...]
# Run from the root of a writable copy of the repo. A wrapper named openbox, first on PATH,
# sleeps $OB_DELAY seconds and then becomes the real openbox. A delay of 30 or more is the
# window manager that never comes: there the new file is expected to fail in words.
# ONLY=old or ONLY=new runs one of the two.
old=$1; new=$2; rounds=$3; shift 3
real=$(command -v openbox)
mkdir -p /tmp/ab/bin
printf '#!/bin/sh\nsleep "${OB_DELAY:-0}"\nexec %s "$@"\n' "$real" > /tmp/ab/bin/openbox
chmod +x /tmp/ab/bin/openbox
PATH=/tmp/ab/bin:$PATH; export PATH
cp tests/test_471_platform_overlay.py /tmp/ab/kept.py
wrong=0
for delay in "$@"; do
  for which in ${ONLY:-old new}; do
    if [ $which = old ]; then cp "$old" tests/test_471_platform_overlay.py; else cp "$new" tests/test_471_platform_overlay.py; fi
    ok=0; bad=0; n=0; what=""; last=""
    while [ $n -lt "$rounds" ]; do
      n=$((n+1))
      OB_DELAY=$delay python3 -m pytest tests/test_471_platform_overlay.py -q -p no:cacheprovider -k "real_x11 and openbox" > /tmp/ab/out.txt 2>&1
      rc=$?
      last=$(tail -1 /tmp/ab/out.txt | cut -c1-70)
      if [ $rc -eq 0 ]; then ok=$((ok+1)); else
        bad=$((bad+1))
        what=$(grep -m1 -o -E "^E +assert [a-z_.= ]+|false after [0-9.]+ s of ticks: [a-z_, ]+|^E +AssertionError: (no|the) window manager[^(]{0,110}|did not come in front" /tmp/ab/out.txt | head -1 | sed -E 's/^E +//')
        [ -n "$what" ] || what=$(grep -m1 -o -E "^E +[A-Za-z]*(Error|Exception|Expired|Iteration).{0,80}" /tmp/ab/out.txt | sed -E 's/^E +//')
        if [ -n "$KEEP" ]; then cp /tmp/ab/out.txt "$KEEP/ab_${which}_${delay}_$n.txt"; fi
      fi
    done
    echo "delay $delay s, $which fixture: $ok of $rounds rounds passed, $bad failed | last: $last | $what"
    if [ $which = new ]; then
      case $delay in
        [3-9][0-9]*) if [ $ok -ne 0 ] || ! echo "$what" | grep -q "no window manager named itself"; then wrong=$((wrong+1)); fi ;;
        *) if [ $bad -ne 0 ]; then wrong=$((wrong+1)); fi ;;
      esac
    fi
  done
done
cp /tmp/ab/kept.py tests/test_471_platform_overlay.py
echo "END new fixture wrong in $wrong of $# delays"
[ $wrong -eq 0 ]
