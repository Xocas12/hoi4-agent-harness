#!/bin/sh
# The fixed file passes its X11 tests and the tests titled #1327 and #1380; each negative control (the
# fixed file with one thing put back) fails the test that is there for it.
pick="real_x11 or 1327 or 1380"
cp tests/test_471_platform_overlay.py /tmp/kept_test_471.py
wrong=0
pytest -q -p no:cacheprovider tests/test_471_platform_overlay.py -k "$pick" > /tmp/control.txt 2>&1
rc=$?
echo "the fixed file: rc=$rc $(tail -1 /tmp/control.txt)"
if [ $rc -ne 0 ]; then wrong=$((wrong + 1)); grep -E "^(FAILED|ERROR|E  )" /tmp/control.txt | cut -c1-400 | head -12; fi
control() {
  cp "ab/$1.py" tests/test_471_platform_overlay.py
  pytest -q -p no:cacheprovider tests/test_471_platform_overlay.py -k "$pick" > /tmp/control.txt 2>&1
  rc=$?
  cp /tmp/kept_test_471.py tests/test_471_platform_overlay.py
  echo "$1: rc=$rc $(tail -1 /tmp/control.txt)"
  grep -E "^(FAILED|ERROR) " /tmp/control.txt | sed -E 's/ - .*//' | cut -c1-220
  if [ $rc -eq 0 ] || ! grep -E "^(FAILED|ERROR) " /tmp/control.txt | grep -q "$2"; then
    wrong=$((wrong + 1)); echo "   NOT AS EXPECTED: wanted a failure of $2"
    grep -E "^E  " /tmp/control.txt | cut -c1-300 | head -6
  fi
}
control mut_one_read the_display_pipe_is_read_to_the_end_of_its_line
control mut_no_connect_wait a_first_connection_is_waited_for
control mut_output_not_kept an_x_server_that_does_not_start_says_why
control mut_error_without_the_server a_display_that_takes_no_connection_is_an_error
control mut_hand_over_without_the_wait a_display_that_takes_no_connection_is_an_error
control mut_sleep_second starts_late
control mut_named_only until_it_answers
control mut_no_wake 'starts_late\|\[openbox\]'
control mut_fixed_ticks a_state_that_comes_late
control mut_one_bare_assert no_check_of_the_panel_script
echo "END negative controls: $wrong not as expected"
[ "$wrong" -eq 0 ]
