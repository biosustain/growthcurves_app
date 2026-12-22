# AutoGrowth design guide

Design decisions and the limitations that follow from them. Add an entry when a decision
restricts what the app can do. What users need to know also goes into
[`markdowns/good_to_know.md`](markdowns/good_to_know.md), which is a page of the app.

## Scope

Growth of microbial cultures in small bioreactors (PioReactor, Chi.Bio), as batch or
turbidostat runs. The processes of interest take minutes to hours, with reads every few
seconds to minutes over hours to weeks.

## Data flow

| Session state | Content | Times |
| --- | --- | --- |
| `df_raw_od_data` | Reads in long format, all reactors | Original time and rounded time |
| `df_wide_raw_od_data` | Reads in wide format, one column per reactor | Rounded or exact |
| `df_processed` | Filtered reads, not trimmed and not calibrated | Elapsed hours |
| `df_rolling` | `df_processed` in the time windows, then calibrated; used by the analysis | Elapsed hours |

Each table is built from the one above it, so options can be changed without a new
upload as long as `df_raw_od_data` still holds what they need.

## Decisions

### Second resolution is enough

- **Decision:** PioReactor times come from `timestamp_localtime`, not from the UTC
  column `timestamp` with microseconds. Rounding is at least 5 s.
- **Why:** sub-second differences are an artefact of when the device logs a read. They
  carry no information about growth.
- **Limitation:** "Keep exact timestamps" is only as exact as `timestamp_localtime`,
  which can be whole seconds.

### Rounding is reversible

- **Decision:** the rounded time is a separate column (`timestamp_rounded` for
  PioReactor, `elapsed_time_in_seconds` for Chi.Bio) next to the original one
  (`timestamp_localtime`, `exp_time`). Reads with the same rounded time are merged in the
  wide table only.
- **Why:** time options can be changed after a session was restored or another page was
  visited, when the uploaded file is gone (`process_data.stored_raw_reads`).

### Aggregation of fast reads is not reversible

- **Decision:** "Aggregate reads faster than 15 s" (PioReactor, off by default) merges
  the reads in `df_raw_od_data` itself (`maybe_aggregate_high_frequency_raw_data`).
- **Why:** it is there to reduce oversampled and long-running experiments, in memory and
  in the session ZIP. Keeping the single reads as well would defeat that.
- **Limitation:** `timestamp_localtime` keeps its name but is overwritten with the start
  of the 15 s bin. Single reads and their times need the original file.
- **In the app:** `AGGREGATED_MARKER` in the loading summary records that reads were
  merged. Apply then warns instead of labelling bin times as exact. Do not change that
  text without handling sessions saved with it. Exact timestamps take precedence: with
  them, reads are never aggregated.

### Uploaded files are not saved with a session

- **Decision:** the session ZIP holds tables and settings, not the uploaded files.
- **Limitation:** a dilution events file has to be uploaded again after a restore.

### Calibration comes last

- **Decision:** `df_processed` stays uncalibrated. Calibration runs on the reads left in
  the time windows. `od_is_calibrated` marks tables from older sessions that are
  calibrated already.
- **Why:** moving a time window recalibrates without a new Apply.

### Curves shorter than the minimum window are not fitted

- **Decision:** sliding-window curves shorter than `min_window_hours` are reported as no
  growth.
- **Why:** µmax of a few minutes of dense reads follows the noise.
- **Limitation:** short windows between dilutions get no µmax (default 0.5 h).

### Changed dilutions clear the analysis

- **Decision:** with automatic detection, an analysis is cleared when the changed reads
  have other dilutions (`pipeline.moved_dilutions`).
- **Limitation:** changes within 25 min of the ends of the time range are not noticed, as
  detection needs reads on both sides. With an events file, only a change of the file,
  its columns or the start time is noticed.
