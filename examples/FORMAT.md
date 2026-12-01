# Synthetic fixtures (all local; nothing is downloaded)

## JSON form

```json
{
  "tapes": 4,
  "read_only": [2],
  "runs": [
    {"tape": 0, "size": 12, "records": [[1, 1], [4, 2], [7, 3]]}
  ]
}
```

`records` are `[key, seq]` pairs. `seq` is the record's original input row
number, must be unique machine-wide, and is the stable tie-breaker for equal
keys. `size` defaults to the record count. Runs on one tape are ordered by
their `position` (defaults to appearance order).

## Text form

```
tapes 4 read_only 2
0 12 1:1,4:2,7:3
1 12 2:4,5:5
2  8 3:6,6:7
```

Columns are `tape size key:seq,key:seq,...`. The `tapes` header is optional
and defaults to 4 tapes with no read-only tapes. Omitting the size column
makes it default to the record count.
