#!/bin/bash
cd "$(dirname "$0")"
attached() {
	if command -v lsusb >/dev/null; then lsusb -d 0fce:adde >/dev/null 2>&1
	else ioreg -p IOUSB -w0 | grep -q 'S1Loader Flash'; fi
}
for i in $(seq 1 15); do
	while attached; do sleep 1; done
	echo "attempt $i: plug the watch in so it enters S1"
	python3 -I s1flash.py --write "$@" > "s1flash-$i.log" 2>&1
	if grep -q 'end session' "s1flash-$i.log" && ! grep -q STOPPED "s1flash-$i.log"; then
		echo "attempt $i: done"
		exit 0
	fi
	echo "attempt $i: $(grep STOPPED "s1flash-$i.log" | cut -c1-120)"
	echo "attempt $i: unplug the watch"
done
exit 1
