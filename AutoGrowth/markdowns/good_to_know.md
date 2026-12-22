# Good to know

What the app does to your reads, and where its limits are.

## Read times

**The original read times are kept.** Rounding ("Round time (s)", 5 s by default) only
lines up the reactors, which are not read at exactly the same moment. The rounded time
is stored next to the original time, so you can change the rounding, or switch to exact
timestamps, and apply the options again without uploading the file again.

**Exact timestamps are as exact as the uploaded column.** For PioReactor the app uses
`timestamp_localtime`, which can hold whole seconds only. Finer times are not needed
here: cultures change over minutes to hours, so fractions of a second reflect when the
device wrote the read rather than anything about growth.

## Aggregating fast reads (PioReactor)

"Aggregate reads faster than 15 s" reduces the size of long or oversampled experiments.
It is off by default and only acts if the reads are on average (median) less than 15 s
apart. Reads are then merged into 15 s bins.

**This cannot be undone without the original file.** The merged reads replace the
uploaded ones in the app:

- `timestamp_localtime` keeps its name, but holds the **start of each 15 s bin** instead
  of the time of a read.
- The OD is the median or mean of the bin, as chosen under "Aggregation method". Other
  columns keep the value of the first read of the bin.
- The raw data on the Downloads page and in a saved session are the merged reads.
- To go back to single reads or exact timestamps, upload the original file again.

Keep your original export if you use this option. The processing summary of Step 3 says
whether reads were merged, and how many rows were left.

With "Keep exact timestamps", no reads are merged and this option is not used.

## Saved sessions

- The uploaded files themselves are not part of a saved session: the reads are, as
  described above, but a dilution events file has to be uploaded again to split the
  reactors at its events.
- Settings presets hold settings only, no data and no experiment ID.

## Minimum window duration

With the sliding window method, a curve shorter than the "Minimum window duration" is
reported as no growth instead of being fitted. With dilutions the default is 0.5 h, so
short windows between two dilutions can be affected.
