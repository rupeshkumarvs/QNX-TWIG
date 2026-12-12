# QNX-Twig target build.
#
# Real target (QNX SDP 8.0 toolchain, the only build that counts as QNX evidence):
#   source ~/qnx800/qnxsdp-env.sh
#   make -C target                 # x86_64 (QEMU target)
#   make -C target ARCH=aarch64le  # Raspberry Pi 4/5 and other ARMv8 boards
#   -> target/build/<arch>/{twigd,twigctl,sensorfuse,ecu_thermal,twigload,twigbench,evt_test,guard_test}
#
# Linux SIMULATION (gcc/clang + target/sim/qnxsim.c; NOT QNX, results are
# labelled linux-sim everywhere):
#   make -C target PLATFORM=linux-sim          # -> target/build/linux-sim/
#   make -C target PLATFORM=linux-sim check    # host unit tests of the C code
#   make -C target PLATFORM=linux-sim SAN=1    # with ASan/UBSan -> target/build/linux-sim-san/

PLATFORM ?= qnx
ARCH     ?= x86_64
WARN      = -Wall -Wextra -Wshadow -Wno-unused-parameter -Wformat=2 -Wstrict-prototypes
CFLAGS   ?= -O2 -g -std=gnu11 $(WARN)
CPPFLAGS  = -Iinclude

ifeq ($(PLATFORM),qnx)
  QCC     ?= qcc
  CC       = $(QCC) -Vgcc_nto$(ARCH)
  AR       = $(QCC) -Vgcc_nto$(ARCH) -A
  CPPFLAGS += -D_QNX_SOURCE
  OUT      = build/$(ARCH)
  SIMOBJ   =
  LDLIBS   =
  ifeq ($(QNX_TARGET),)
    ifneq ($(MAKECMDGOALS),clean)
      $(error QNX SDP 8.0 environment not set: source qnxsdp-env.sh first, or use PLATFORM=linux-sim)
    endif
  endif
else ifeq ($(PLATFORM),linux-sim)
  CC      ?= cc
  AR       = ar rcs
  CPPFLAGS += -Isim/include -D_GNU_SOURCE -DTWIG_LINUX_SIM=1
  CFLAGS  += -Werror -pthread
  # a sanitizer build gets its own directory, so its objects never mix with a normal build's
  OUT      = build/linux-sim$(if $(filter 1,$(SAN)),-san,)
  SIMOBJ   = $(OUT)/qnxsim.o
  LDLIBS   = -pthread -lrt
  ifeq ($(SAN),1)
    CFLAGS += -fsanitize=address,undefined -fno-omit-frame-pointer
    LDFLAGS += -fsanitize=address,undefined
  endif
else
  $(error PLATFORM must be qnx or linux-sim)
endif

BINS = $(OUT)/twigd $(OUT)/twigctl $(OUT)/sensorfuse $(OUT)/ecu_thermal $(OUT)/twigload \
       $(OUT)/twigbench $(OUT)/evt_test $(OUT)/guard_test

all: $(BINS)

$(OUT):
	mkdir -p $@

$(OUT)/qnxsim.o: sim/qnxsim.c sim/qnxsim.h | $(OUT)
	$(CC) $(CFLAGS) -c -o $@ $<

$(OUT)/libtwig.o: libtwig/twig.c include/twig/twig.h include/twig/trace.h | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) -c -o $@ $<

$(OUT)/libtwig.a: $(OUT)/libtwig.o $(SIMOBJ)
	rm -f $@
	$(AR) $@ $^

$(OUT)/twigd: twigd/twigd.c include/twig/trace.h twigd/evt.c twigd/evt.h twigd/sha256.c twigd/sha256.h twigd/guard.c twigd/guard.h $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ twigd/twigd.c twigd/evt.c twigd/sha256.c twigd/guard.c $(OUT)/libtwig.a -lm $(LDLIBS)

$(OUT)/twigctl: twigctl/twigctl.c $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ $< $(OUT)/libtwig.a $(LDLIBS)

$(OUT)/sensorfuse: demo/sensorfuse.c $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ $< $(OUT)/libtwig.a -lm $(LDLIBS)

$(OUT)/ecu_thermal: demo/ecu_thermal.c $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ $< $(OUT)/libtwig.a -lm $(LDLIBS)

$(OUT)/twigload: demo/twigload.c $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ $< $(OUT)/libtwig.a $(LDLIBS)

$(OUT)/twigbench: bench/twigbench.c $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ $< $(OUT)/libtwig.a $(LDLIBS)

# Golden-vector test of the EVT module (portable C; run on the QNX target or host).
$(OUT)/evt_test: tests/evt_test.c tests/evt_vectors.inc twigd/evt.c twigd/evt.h | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ tests/evt_test.c twigd/evt.c -lm

# Host unit tests of portable C (EVT, SHA-256, histogram, schema checks).
$(OUT)/unit_test: tests/unit_test.c include/twig/trace.h twigd/evt.c twigd/sha256.c $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ tests/unit_test.c twigd/evt.c twigd/sha256.c $(OUT)/libtwig.a -lm $(LDLIBS)

# The deterministic guardrail core on scripted window sequences; its output
# is compared with host/twig/guard.py by host/tests/test_guard_c.py.
$(OUT)/guard_test: tests/guard_test.c twigd/guard.c twigd/guard.h | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -Itwigd -o $@ tests/guard_test.c twigd/guard.c -lm

# A hostile client for twigd (seeded random messages); run by host/tests/test_fuzz.py
# and, against the ASan/UBSan build, by CI.
$(OUT)/msg_fuzz: tests/msg_fuzz.c $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ $< $(OUT)/libtwig.a $(LDLIBS)

# End-to-end release timing (T15) against a running twigd: host/tests/test_release_c.py.
$(OUT)/release_test: tests/release_test.c $(OUT)/libtwig.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ $< $(OUT)/libtwig.a $(LDLIBS)

ifeq ($(PLATFORM),linux-sim)
check: $(OUT)/evt_test $(OUT)/unit_test $(OUT)/release_test $(OUT)/guard_test $(OUT)/msg_fuzz
	$(OUT)/guard_test > $(OUT)/guard_vectors.jsonl && tail -n 1 $(OUT)/guard_vectors.jsonl
	$(OUT)/evt_test
	$(OUT)/unit_test
else
check: $(OUT)/evt_test $(OUT)/guard_test
	@echo "copy $(OUT)/evt_test and $(OUT)/guard_test to the QNX target and run them; each exits 0 on success"
endif
test: check

# Fuzzing twigd's message dispatcher (fuzz/fuzz_twigd.c), Linux simulation only.
#   make -C target PLATFORM=linux-sim fuzz FUZZ_SECONDS=60   # libFuzzer: needs clang
#   make -C target PLATFORM=linux-sim fuzz-replay            # committed corpus, gcc or clang
# Both build with ASan and UBSan; any finding stops the run with a non-zero exit.
FUZZ_SECONDS ?= 30
FUZZ_CC      ?= clang
FUZZ_OUT      = build/fuzz
FUZZ_SAN      = -O1 -g -std=gnu11 $(WARN) -Werror -pthread \
                -fsanitize=address,undefined -fno-sanitize-recover=undefined -fno-omit-frame-pointer
FUZZ_SRC      = fuzz/fuzz_twigd.c twigd/evt.c twigd/sha256.c twigd/guard.c libtwig/twig.c
FUZZ_DEPS     = $(FUZZ_SRC) twigd/twigd.c twigd/evt.h twigd/sha256.h twigd/guard.h include/twig/twig.h \
                include/twig/trace.h sim/qnxsim.c sim/qnxsim.h

ifeq ($(PLATFORM),linux-sim)
# qnxsim.c defines _GNU_SOURCE itself, so it is compiled without CPPFLAGS (as above).
$(FUZZ_OUT)/fuzz_twigd: $(FUZZ_DEPS)
	mkdir -p $(FUZZ_OUT)
	$(FUZZ_CC) $(FUZZ_SAN) -fsanitize=fuzzer-no-link -c -o $(FUZZ_OUT)/qnxsim-fuzz.o sim/qnxsim.c
	$(FUZZ_CC) $(CPPFLAGS) $(FUZZ_SAN) -fsanitize=fuzzer -o $@ $(FUZZ_SRC) $(FUZZ_OUT)/qnxsim-fuzz.o -lm -lrt

$(FUZZ_OUT)/replay_twigd: $(FUZZ_DEPS) fuzz/replay.c
	mkdir -p $(FUZZ_OUT)
	$(CC) $(FUZZ_SAN) -c -o $(FUZZ_OUT)/qnxsim-replay.o sim/qnxsim.c
	$(CC) $(CPPFLAGS) $(FUZZ_SAN) -o $@ fuzz/replay.c $(FUZZ_SRC) $(FUZZ_OUT)/qnxsim-replay.o -lm -lrt

fuzz: $(FUZZ_OUT)/fuzz_twigd
	mkdir -p $(FUZZ_OUT)/corpus
	$< -max_total_time=$(FUZZ_SECONDS) -print_final_stats=1 -dict=fuzz/twigd.dict \
	   $(FUZZ_OUT)/corpus fuzz/corpus

fuzz-replay: $(FUZZ_OUT)/replay_twigd
	$< fuzz/corpus
endif

clean:
	rm -rf build

.PHONY: all clean check test fuzz fuzz-replay
