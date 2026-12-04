// Package pagecodec implements the archival page encoding described in the
// task: monotonic logical addresses and signed values are packed into pages
// with delta-compressed normal records and absolute restart records, a
// variable-length encoded restart directory at the page tail, and an exact
// dynamic program that chooses page boundaries and restart points to minimize
// the frequency-weighted bytes scanned from each record's nearest restart.
//
// Wire format (all integers use LEB128-style unsigned varints; signed integers
// are zigzag-mapped before varint encoding):
//
//	Page      = DataSection Directory Trailer
//	DataSection = encoded records concatenated in order
//	Directory = uvarint(nRestarts)
//	            uvarint(offset_0) ... uvarint(offset_{nRestarts-1})
//	Trailer   = uint32 little-endian byte length of Directory
//
// Offsets are absolute byte offsets of restart records from the start of the
// page (which is also the start of DataSection). The trailer is fixed-width
// metadata; every integer that belongs to the record stream or to the restart
// directory uses the variable-length encoding.
package pagecodec
