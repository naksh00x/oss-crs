# libpng_read_fuzzer: 3 trials per arm, 15 minutes each

Median of the trials. Coverage is measured by replaying each final corpus on the
`-fprofile-instr-generate` build, so both arms are counted the same way.

| | before (libpng seeds) | after (seeds + generated) | change |
|---|---|---|---|
| line coverage | 5682/13237 (42.93%) | 5862/13237 (44.28%) | +180 (+1.36 pts) |
| branch coverage | 2052/5826 (35.22%) | 2146/5826 (36.83%) | +94 (+1.61 pts) |
| functions hit | 210 | 212 | +2 |
| libFuzzer edges (cov) | 1,643 | 1,717 | +74 |
| libFuzzer features (ft) | 5,511 | 6,537 | +1,026 |
| starting corpus | 206 | 1,206 | +1,000 |
| final corpus | 1,358 | 2,511 | +1,153 |
| executions | 5,169,930 | 6,038,691 | +868,761 |

## Per file (median lines / branches)

| file | before | after |
|---|---|---|
| pngrutil.c | 1900/2615 lines, 759 branches | 1978/2615 lines, 787 branches |
| png.c | 714/1701 lines, 311 branches | 816/1701 lines, 372 branches |
| pngset.c | 623/1146 lines, 226 branches | 623/1146 lines, 228 branches |
| pngread.c | 683/2305 lines, 250 branches | 683/2305 lines, 251 branches |
| pngrtran.c | 1047/3444 lines, 350 branches | 1047/3444 lines, 350 branches |

## Functions reached in every after trial and in no before trial

- `png_icc_check_header`
- `png_icc_check_tag_table`

## Functions reached in every before trial and in no after trial

- none
