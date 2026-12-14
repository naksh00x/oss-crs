#!/bin/bash
set -euo pipefail

if [ $# -ne 2 ]; then
    echo "usage: $0 GENERATED_DIR OUT_DIR" >&2
    exit 2
fi

generated=$(realpath "$1")
out=$(realpath -m "$2")
trials=${TRIALS:-3}
budget=${BUDGET:-900}
cpus=${CPUS:-$(seq -s, 0 $(($(nproc) - 1)))}
fuzzer=/out/fuzz/libpng_read_fuzzer
cov_binary=/out/cov/libpng_read_fuzzer
seeds=/out/seed_corpus

IFS=, read -r -a cpu_list <<< "$cpus"
needed=$((trials * 2))
if [ "${#cpu_list[@]}" -lt "$needed" ]; then
    echo "need $needed cpus for $trials trials per arm, got ${#cpu_list[@]} ($cpus)" >&2
    exit 2
fi

mkdir -p "$out"
slot=0
pids=()
for arm in before after; do
    for trial in $(seq 1 "$trials"); do
        dir="$out/$arm-$trial"
        rm -rf "$dir"
        mkdir -p "$dir/corpus"
        cp "$seeds"/* "$dir/corpus/"
        if [ "$arm" = after ]; then
            cp "$generated"/* "$dir/corpus/"
        fi
        ls "$dir/corpus" | wc -l > "$dir/initial-count"
        cpu=${cpu_list[$slot]}
        slot=$((slot + 1))
        (
            cd "$dir"
            taskset -c "$cpu" "$fuzzer" \
                -dict=/out/fuzz/png.dict \
                -seed="$trial" \
                -max_total_time="$budget" \
                -rss_limit_mb=2560 \
                -timeout=25 \
                -print_final_stats=1 \
                corpus > fuzz.log 2>&1 || echo $? > fuzz.exit
        ) &
        pids+=($!)
        echo "started $arm trial $trial on cpu $cpu ($(cat "$dir/initial-count") seeds)"
    done
done

for pid in "${pids[@]}"; do
    wait "$pid"
done
echo "fuzzing done, replaying corpora on the coverage build"

for dir in "$out"/before-* "$out"/after-*; do
    python3 /opt/eval/coverage.py "$cov_binary" "$dir/corpus" -o "$dir/coverage.json"
done
