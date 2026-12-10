# Building for QNX 8.0 (x86_64)

Requires QNX SDP 8.0 (free non-commercial license via
QNX Everywhere; a myQNX account is required to obtain it).

```sh
. ~/qnx800/qnxsdp-env.sh   # adjust to your install path
make TARGET=x86_64
# deploy to target/QEMU, then:
./deadline_probe 10 > measurements.csv
```

Then on the host:

```sh
python3 -m qnx_deadline_lab report spec.json measurements.csv
```
