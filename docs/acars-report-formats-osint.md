# ACARS report formats: public research and local message alignment

Research date: **October 15, 2026**. Scope: publicly accessible technical
documentation, manufacturer publications, investigation reports, and source
code from public decoder projects. This is an engineering research reference
for the receiver and its future UI, not an aircraft troubleshooting manual.

## Findings

- There is no single airline-report schema behind every ACARS label. The
  link protocol, application envelope, report family, and airline configuration
  are separate layers.
- Several families have useful public structures: OOOI events, Media Advisory,
  ADS-C/CPDLC, FMC position/progress/flight-plan messages, selected airline
  position reports, and Airbus maintenance reports.
- Public ACMS descriptions confirm that operators can change report fields,
  formats, and triggers. An aircraft type or `#DFB` prefix is insufficient to
  identify every numeric column.
- The two N16732 fragments **do match a recurring local family** with
  **80-character sample records**. Nine earlier opening blocks connect this
  structure with an opaque `PNM4G941` header. This is a substantial structural
  alignment, but no matching public parameter dictionary was found.
- We can extract the N16732 values into stable, unnamed slots without inventing
  units. Those results should be displayed as an experimental structural
  interpretation, not as confirmed altitude, temperature, or engine readings.

Related project documents:

- [Message interpretation and UI design reference](acars-message-interpretation-and-ui-design.md).
- [Cockpit UI visual references](acars-ui-reference.md).
- [Fixed October 12 reference data](acars_20261012.reference.jsonl), whose
  original 478 records and line order remain unchanged.

## 1. Evidence levels and research method

| Evidence level | What it establishes | What it does not establish |
|---|---|---|
| **Published primary documentation** | Protocol roles, documented message fields, manufacturer configurability, or an investigated example. | That every aircraft uses the same software or report configuration. |
| **Implementation-backed structure** | A public parser recognizes a particular syntax and interprets specified fields. | Manufacturer approval or correctness for every superficially similar variant. |
| **Locally measured structure** | Repeated widths, literals, field boundaries, and consistency with our captured headers. | Physical parameter names, units, scaling, or the triggering condition. |
| **Hypothesis** | A possible interpretation to test against an independent reference. | A production-ready decoded value. |

The research inspected sources rather than installing third-party decoders
into the active receiver. No radio hardware was opened. All log analysis was
read-only; no received payloads were uploaded to external services.

Searches included the literal identifiers `PNM4G941`, `M4G941`, `#DFBPN`, and
combinations of ACARS, `DFB`, United, report formats, and the repeated numeric
patterns. Negative findings are limited to these searches and the repositories
inspected; they do not prove that a layout is unavailable elsewhere.

### Public source revisions inspected

| Project | Revision | Commit date, UTC | Purpose |
|---|---|---|---|
| [Airframes message research][research-root] | `d2a44817ae0a059603c816ae737b02e7730983bd` | 2026-03-15 | Examples, proposed formats, and unresolved research. |
| [Airframes TypeScript decoder][ts-root] | `b5107ffa7da28462eb80475bd300080c94be8841` | 2026-10-14 | Actual recognizers, field extraction, checksums, and tests. |
| [Plane Watch ACARS parser][go-root] | `16d30da6bd7c7ac86403a207cd8fca59bf29b390` | 2026-10-05 | Independent recognizers and explicit notes about unparsed fields. |

Links to these projects below use pinned revisions. Other publications are
identified by publisher and document rather than treated as a promise of the
latest aircraft software. Full licensed ARINC specifications were not obtained;
standard scopes and public implementations were used where available.

## 2. Separate the layers before choosing a parser

| Layer | Example in our data | Public reference | Parsing consequence |
|---|---|---|---|
| Radio and ACARS link | Frequency, mode, label, acknowledgment, block ID, aircraft address. | [ARINC 618 public scope][sae618]. | These fields do not define the application columns. |
| Ground/application services | Label conventions, routing, Media Advisory. | [ARINC 620 public scope][sae620]. | Interpret the payload according to the service and version. |
| ATS application envelope | `.ADS`, `.AT1`, `.DIS`, `.DR1`. | [libacars ARINC parser][lib-arinc]. | Locate the envelope, decode its application, and validate its checksum. |
| Avionics source selection | `H1` followed by `#DFB`, `#CFB`, or `#M1B`. | [EUROCONTROL sublabel analysis][eurocontrol]. | Strip recognized framing before parsing the next layer. |
| Particular report/configuration | `PNM4G941`, `REP032`, `FST01`, `POS...`. | Manufacturer configuration information and the matching parser/profile. | Use a specific schema, retaining unknown fields. |

In `#DFB`, the two-character sublabel is **DF**; the final `B` belongs to the
framing. EUROCONTROL identifies DF with flight-data acquisition, CF with
central fault reporting, and M1 with the flight management computer. They
identify an onboard source, not a universal report dictionary. [Source][eurocontrol].

Teledyne's AGS documentation explicitly allows operators to select parameters,
design reports, and change the conditions under which reports are generated,
stored, and transmitted. This explains why a public example from one aircraft
may be structurally related to another without sharing its parameter layout.
[Source: Teledyne][teledyne-ags]. Honeywell similarly describes configurable
AOC databases for operational and maintenance reporting. [Source: Honeywell][honeywell-aoc].

## 3. Catalog of publicly identifiable report families

The following are useful families, not an exhaustive list of all airline
messages. Grammars are descriptive; angle-bracket items are explanatory
placeholders, not literal transmitted text.

### 3.1 OOOI operational events

The existing decoder implements simple forms such as:

```text
QA: <airport:4><OUT time:4>...
QB: <airport:4><OFF time:4>...
QC: <airport:4><ON time:4>...
QD: <airport:4><IN time:4>...

QP: <departure:4><destination:4><OUT time:4>...
QQ: <departure:4><destination:4><OFF time:4>...
QR: <departure:4><destination:4><ON time:4>...
QS: <departure:4><destination:4><IN time:4>...
```

OUT means leaving the parking position; OFF is takeoff; ON is landing; IN is
arrival at the parking position. Times in these short forms are HHMM; a date
must be associated carefully, particularly around midnight. Trailing fields
and fuel quantities require their own profile. The concrete offsets are in
[the pinned acarsdec label parser][acars-label].

**Local relevance:** the earlier N584QS verification capture included QR and QS
messages. These are appropriate inputs for an event timeline when the date
and flight association can be established.

### 3.2 Media Advisory: aircraft link status

The public libacars parser supports the version-zero shape:

```text
0 <E|L> <affected-link> <HHMMSS> <available-links> [/additional-text]
```

The spaces above are explanatory. E means established; L means lost. Examples
of link codes include V for VHF ACARS, S for default SATCOM, and 2 for VDL2.
Preserve additional text and unknown/new codes rather than silently discarding
them. [Source: libacars implementation][lib-media].

**Local match:** reference line 68, `0LS142259V`, reports a SATCOM link lost at
14:22:59 UTC, with VHF available. It is an aircraft communications event,
independent of the local SDR's reception status.

### 3.3 ARINC-622 envelope and ADS-C/CPDLC

A supported binary-envelope shape is:

```text
[/]<ground-address:4 or 7>.<IMI:3><aircraft-address:7><hex-body><CRC:4 hex>
```

The aircraft address is fixed-width and may include a leading padding dot;
not every visible dot is a separate delimiter. The IMI dispatches the payload:

| IMI | Application |
|---|---|
| `ADS` | ADS-C reports, acknowledgments, or other ADS-C content. |
| `DIS` | ADS-C disconnect request. |
| `AT1` | FANS-1/A CPDLC message. |
| `CR1`, `CC1`, `DR1` | CPDLC connection request, confirmation, and disconnect request. |

ADS-C uses typed groups; CPDLC uses a binary application encoding. They cannot
be decoded by treating all hex bytes as ASCII. libacars provides application
parsing and integrity checks. [Source][lib-arinc].

**Local match:** the fixed log contains `.ADS` traffic, two `.AT1` records, and
disconnect-related traffic. These are established candidates for a future
libacars integration; the compact native build currently omits it.

### 3.4 Character-oriented ATIS and related requests

Our B9 examples contain forms such as:

```text
/KJFK.TI2/040KJFKAC20C
```

This exposes the addressed airport and a TI2 application marker. Preserve the
request codes and checksum-like suffix until their particular application
layout is selected. A request record is not the returned weather/runway
information. Public label references identify B9 and 5D as ATIS requests,
while the received ATIS uses another message/application form.
[Source: decoder manufacturer's label reference][hoka-labels].

### 3.5 FMC POS: position, waypoints, and times

A common short FMC shape, after removing `#M1B`, is:

```text
POS<position>,<waypoint>,<HHMMSS>,<FL>,<next-waypoint>,<ETA>,<following-waypoint>,<temperature>,<extra>,<extra>/TS<HHMMSS>,<date><CRC>
```

Variants change optional fields and sometimes their positions. The inspected
TypeScript helper parses this family with degrees and decimal minutes,
flight level in hundreds of feet, waypoint times, and signed temperature
notation. It also validates supported four-hex-character checksums.
[Source: FMC helper][ts-fmc], [coordinate implementation][ts-coordinates].

**Local match and validation:** reference line 65:

```text
#M1BPOSN42027W071168,ASPEN,142147,340,PVD,142429,TRAIT,M42,25846,285/TS142147,121026C928
```

The matching public implementation gives:

| Field | Result |
|---|---|
| Position | 42°02.7′ N, 071°16.8′ W = **42.045°, -71.280°**. |
| Waypoints | ASPEN, then PVD, then TRAIT. |
| Report/waypoint times | 14:21:47 UTC; next listed ETA 14:24:29 UTC. |
| Flight level | FL340. |
| Temperature token | `M42`, interpreted by this profile as minus 42 °C. |
| Remaining values | `25846` and `285` retained without a new interpretation here. |
| Application checksum | **C928**, recomputed successfully using the inspected nibble-reversed CRC-16/IBM-SDLC implementation. |

This is an implementation-backed decode of a matching syntax, with an
independent checksum calculation on our payload. The checksum confirms
payload integrity, not the correctness of every semantic interpretation.

### 3.6 FMC FPN, PRG, and PWI

Public implementations recognize slash-separated message identifiers and
information elements. Examples include `FPN` for flight-plan content, `PRG`
for progress reports, and PWI-related requests or wind information. Common
elements include `FN` for flight identity, `TS` for time/date, `DT` for
destination information, and `RP` for route content. Parsing must retain
unrecognized elements. [Source: FMC helper][ts-fmc].

The inspected independent progress parser extracts a destination, optional
callsign, report time, and route origin when its checks succeed, while leaving
many progress values unresolved. [Source: progress parser][go-progress].

**Local matches:** reference line 426 contains an `OE-LPD` PWI request with
several flight levels and a transatlantic waypoint list. Line 444 contains a
`G-RAES` PRG report naming `EGLL` and runway `09R`; its terminal checksum
**61F3** also recomputed successfully. This confirms the FMC family without
making every number in its `/PR` section a known quantity.

### 3.7 British Airways-style FST flight-status reports

A local example at reference line 69 is:

```text
FST01EGLLKJFKN423239W0711474380  89 463 M50C 6025021919944813112514581423
```

The inspected TypeScript profile recognizes a five-character `FST01` prefix,
two four-character airports, six latitude digits, seven longitude digits,
and the following flight-level digits. For that exact variant it yields
`EGLL` → `KJFK`, **42.3239°, -71.1474°**, and FL380. It deliberately leaves
the trailing fields unparsed. [Source][ts-fst].

This is not a rule for every label 15 message: the fixed log also contains
corporate-aircraft position forms beginning `(2`. The parser must recognize
the prefix and widths before choosing a coordinate conversion.

### 3.8 Label 16 position families and AUTPOS

Public parsers cover several unrelated layouts under label 16:

- Comma-separated reports with explicit decimal coordinates.
- `POSA1` waypoint reports.
- Named-waypoint reports with optional message/flight prefixes.
- `/AUTPOS/LLD` reports with explicitly segmented degrees/minutes/seconds and
  further tagged fields such as `/ALT`, `/SAT`, `/WND`, `/TAT`, and `/FOB`.

Recognizers and examples are available in the
[Plane Watch label 16 patterns][go-label16] and
[Airframes AUTPOS implementation][ts-autpos]. Some trailing quantities remain
profile-dependent, including fuel scaling. A successful match of the position
prefix does not establish all following units.

**Local match:** reference line 195 uses `POSA1`; several others use explicit
decimal coordinates. Neither layout resembles the user's N16732 numeric
sample blocks.

### 3.9 Air Canada-style AGFSR

The public TypeScript implementation recognizes slash-delimited `AGFSR`
reports under label 4T with a flight identifier, departure/arrival days,
IATA route pair, time, position, flight level, and additional fields. It
retains unresolved fields rather than fully interpreting the remainder.
[Source][ts-agfsr].

**Relevance:** an identifiable airline-operational family with a substantially
different delimiter/header structure from PNM samples. No AGFSR match was
established for the two target fragments.

### 3.10 Jetstar DAT reports

Public first-hand reception notes document Jetstar label 2L messages with
explicit keys such as `DAT`, `UTC`, `REG`, `FLT`, `ZFW`, and `FOB`. Those notes
leave several units and abbreviations unresolved. They are useful examples
of airline-specific keyed reports, not a universal OOOI or weight/fuel schema.
[Source: original community observations][jetstar-dat].

**Relevance:** recognize the keys and preserve their text; do not import a
guessed fuel multiplier from another fleet. No match to the N16732 fragments.

### 3.11 Airbus ACMS long and short report headers

Public implementation-backed structures include:

```text
A320,<counter>,1,1,TB.../REP032,.../C1.../C2.../C3...

R04/A33004,1,1
C1,<registration>,<date>,<time>,<departure>,<destination>,<callsign>,...
```

The Plane Watch parser extracts aircraft series, report identifier, and
recognized common-header fields. Its own comments explicitly leave the
meaning of some counter/TB fields unresolved. `CC` and `C1` blocks, omitted
times, placeholders, and other variants require separate matches.
[Source: ACMS recognition patterns][go-acms].

Reference line 5 explicitly identifies an Airbus `REP032` hydraulic report.
Other local examples include `REP001`, `REP037`, `REP038`, and the A330
`R39/A33039` form. The repeated `C`, `N`, `S`, `T`, and `V` section identifiers
are not globally interchangeable parameter names.

EUROCONTROL identifies `REP004` as a takeoff report in its studied ACMS data.
That is useful context, not proof that every operator's report 004 has
identical fields. [Source][eurocontrol].

### 3.12 Airbus report 239 and route-bearing reports

The inspected Plane Watch implementation supports a report-239 fixed-width
record after a long header and recognizes route-bearing 281, 291, and 76401
forms. It validates the registration and plausible airports, and intentionally
does not interpret every intermediate number. Some 76401 examples are from
Southwest aircraft. [Source: ACMS patterns][go-acms],
[fixed-width report-239 extraction][go-acms-parser].

**Local relevance:** several `N8xxNW` reports contain `R39/A33039` and a body
starting `239`. They are related research leads. The inspected long-header
report-239 recognizer is not, by itself, proof that it supports the local
short-header variant or that its offsets can be copied unchanged.

### 3.13 Airbus CF fault and warning reports

A documented maintenance pattern is:

```text
.1/FLR/FR<YYMMDDHHMM> <ATA:6><phase:2><source><class>,<identifiers...>,<fault text>,<HARD|INTERMITTENT>
```

Warning/cockpit-effect reports use a related `.1/WRN/WN...` form. The BEA
explains the distinction between source, fault class, correlated identifiers,
timing, and cockpit effects. It also explains that a fault report can describe
a monitoring condition rather than establish an internally failed unit.
[Source: BEA, pages 25–27 and 51][bea-first].

**Local alignment:** the October 14 `N821NW` message `C17A` has report time
21:02 UTC, ATA reference `341234`, phase `06`, source `AFS`, class `1`,
equipment text `ADIRU2(1FP2)`, and classification `HARD`. The raw report
remains the evidence; an exact root-cause diagnosis requires more context.

### 3.14 AMDAR/AOS meteorological reports

WMO identifies multiple AMDAR onboard-software standards, including AOSFRS
and ARINC-620 meteorological-report versions, with different uplink/downlink
formats. Thus temperature-like numbers do not establish an AMDAR message.
[Source: WMO][wmo-amdar].

**Relevance:** a promising standardized family when its version/header is
recognized. No AMDAR header or matching version-specific parameter layout
was established for the two N16732 fragments.

### 3.15 MIAM and Boeing OHMA

libacars supports MIAM and Boeing OHMA, in addition to ADS-C, CPDLC, and
Media Advisory. These introduce further application framing and, for some
messages, compression. They require their own decoders; a compressed payload
is not a list of fixed-width decimal parameters. [Source][lib-readme].

**Relevance:** these are supported public-decoder families to consider for
future coverage. The inspected N16732 messages instead contain regular
printable numeric records with a repeated marker. No MIAM/OHMA framing match
was found for them.

## 4. Airline/fleet associations: examples, not global rules

| Association seen locally or in the cited implementation/examples | Identifiable family | Limit |
|---|---|---|
| United-tagged local aircraft | `PNM4G941` numeric samples; other aircraft send Airbus `/REP...` reports. | Even one airline uses multiple avionics/report families. |
| British Airways-tagged local aircraft | `FST01`, FMC POS/PRG/PWI, and numeric `#10B`/`#DFB` reports. | A readable FST parser does not decode its ACMS payloads. |
| Singapore/American-tagged local aircraft | FMC POS and other condition/maintenance reports. | Similar FMC syntax can occur across airlines. |
| Northwest-style identifiers on local N8xxNW aircraft | Airbus short-header `R39/A33039`/`239` reports and crew messages. | Preserve transmitted identifiers; the prefix alone does not identify the current operator. |
| Qantas in original community observations | Airbus short headers such as `R04/A33004` and report-specific sections. | Examples establish syntax, not all section units. [Source][qantas-notes]. |
| Jetstar in original community observations | Keyed `DAT` reports. | Several scales remain unknown. [Source][jetstar-dat]. |
| Air Canada-style examples in public parsers | `AGFSR` operational reports. | Require the exact recognized delimiter/field variant. [Source][ts-agfsr]. |
| Southwest examples in public parsers | Extended FMC position and 76401 route records. | Some content is shared across avionics implementations. [Sources][go-h1], [ACMS][go-acms]. |

Numeric report identifiers such as `ACM220`, `ACM301`, `SB0122`, and the local
PNM identifier are useful discriminators. They must not become a global
dictionary of field meanings without a configuration-specific source.

## 5. Aligning the N16732 fragments

### 5.1 Exact target observations

The user supplied two `H1` / `#DFB` blocks from N16732, flight identifier UA0593:

| Message | Reception UTC | Reception Eastern | Source in local October 15 log |
|---|---|---|---|
| `D17E` | 11:57:49.807 | 07:57:49.807 | Line 75. |
| `D18G` | 12:00:52.760 | 08:00:52.760 | Line 77. |

Both end with ETB: more blocks follow. `D17` and `D18` are different message
groups, and E/G are fragment sequence characters. The blocks must not be
joined across those groups to manufacture a complete report. The current
decoder's JSON `end: true` corresponds to ETB, not “report complete.”
[Source: decoder JSON writer][acars-output].

### 5.2 Local corpus and normalization

The analysis froze read-only prefixes of the October 11–15 daily files:
**1,866 JSON records** in total. Later appends do not change these measurements.
The prefix sizes and hashes are recorded in Appendix A.

For the structural search:

1. Select payloads beginning with the literal `#DFB`.
2. Remove those four framing characters in a derived working string.
3. Remove CR and LF from that working string, preserving **every space**.
4. Locate occurrences of the exact pattern `([0-5][0-9])11-00001100`.
5. Measure the substring between adjacent matches within the same captured
   block. Do not bridge missing fragments or concatenate different reports.

The results were:

| Measurement | Result |
|---|---:|
| Sample-to-sample intervals found | **141** |
| Distinct observations after deduplicating by tail, flight, report group, and row text | **138** |
| Width of every measured interval | **80 characters** |
| Increment of the first two digits, modulo 60, in every measured interval | **5** |
| Aircraft registrations represented | **8** |
| Opening blocks with `PNM4G941` and a first sample marker | **9** |
| Width before that marker, excluding `#DFB` and CR/LF | **63 characters in all 9** |

Intervals by file: October 11 **21**, October 12 **58**, October 13 **20**,
October 14 **36**, and October 15 **6**. These are qualifying intervals inside
received blocks, not counts of complete reports or unique flight events.

The two-digit value behaves like a seconds counter. A five-second sampling
cadence is a useful hypothesis, but the observed modulo-60 increment alone
does not verify its time unit or provide a full sample timestamp.

### 5.3 Header association from earlier aircraft

Nine opening blocks in earlier daily files expose the same repeated body
structure. An example is October 12, line 120, N16709 / UA0375, `D18A`:

```text
PNM4G941N16709101215062785 17903750KEWRKBOSDESC892978876605RBTL
```

That is the **63-character header only**, after removal of `#DFB` and before
the first sample. The following measured boundaries hold for those nine
observed headers; this is a locally inferred profile, not a published schema:

| Columns, 1-based inclusive | Example value | Interpretation/evidence |
|---|---|---|
| 1–8 | `PNM4G941` | Opaque family/configuration identifier. No reliable public expansion found. |
| 9–14 | `N16709` | Matches the transmitted registration in all nine headers. |
| 15–18 | `1012` | MMDD interpretation agrees with the daily-file dates. Year is not in this field. |
| 19–22 | `1506` | HHMM-shaped report-time field; do not replace the reception timestamp with it. |
| 23–30 | `2785 179` | Eight characters of unresolved content. |
| 31–34 | `0375` | Matches the four flight digits in all nine headers. |
| 35 | `0` | Constant in these observations; meaning unresolved. |
| 36–39 | `KEWR` | Departure-airport-shaped field. |
| 40–43 | `KBOS` | Destination-airport-shaped field. |
| 44–47 | `DESC` | Phase-like token; also observed `CLMB` and `CRS `, including padding. |
| 48–53 | `892978` | Six-digit identifier, stable for this airframe across observed reports; meaning unresolved. |
| 54–59 | `876605` | Second six-digit identifier, likewise stable in these observations. |
| 60–63 | `RBTL` | Four-character tag. `LBTL`, `CLMB`, and `DESC` also occur; expansion unresolved. |

The nine opening blocks came from four aircraft: N25705, N16709, N39728,
and N13720. Their registration and flight-digit fields were checked against
the outer ACARS headers. The sample structure also occurs in other tails,
including N16732. This supports a **shared local report family** without
establishing identical physical parameter mappings for every aircraft.

The two target fragments have no opening header. Their association with this
family is therefore structural, not a recovered `PNM4G941` header from N16732.

### 5.4 Recovered complete sample records

After the normalization above, one complete 80-character record is visible
between adjacent markers inside each target block:

```text
D17E:
0611-00001100 20999 20999    79    794247++++++ 71 -16.0   6.310.657 11704 11684

D18G:
0611-00001100 18020 18187    33    342121++++++101 -11.3   7.810.602  9228  9208
```

These are derived views of exact received characters, not repaired or
interpolated values. The same counter `06` in two different report groups
does not establish that they represent the same sample time.

### 5.5 Candidate slots and aligned values

`U01`–`U12` are **names invented for this analysis**, not aircraft parameter
mnemonics. The boundaries below provide a usable candidate layout. Numeric
scaling, physical meaning, and some possible subfield splits remain unresolved.
Quoted strings preserve padding.

| Columns, 1-based inclusive | Width | Slot | D17E value | D18G value |
|---|---:|---|---|---|
| 1–2 | 2 | Counter | `"06"` | `"06"` |
| 3–13 | 11 | Repeated marker | `"11-00001100"` | `"11-00001100"` |
| 14–19 | 6 | U01 | `" 20999"` | `" 18020"` |
| 20–25 | 6 | U02 | `" 20999"` | `" 18187"` |
| 26–31 | 6 | U03 | `"    79"` | `"    33"` |
| 32–37 | 6 | U04 | `"    79"` | `"    34"` |
| 38–41 | 4 | U05 | `"4247"` | `"2121"` |
| 42–47 | 6 | U06 | `"++++++"` | `"++++++"` |
| 48–50 | 3 | U07 | `" 71"` | `"101"` |
| 51–56 | 6 | U08 | `" -16.0"` | `" -11.3"` |
| 57–62 | 6 | U09 | `"   6.3"` | `"   7.8"` |
| 63–68 | 6 | U10 | `"10.657"` | `"10.602"` |
| 69–74 | 6 | U11 | `" 11704"` | `"  9228"` |
| 75–80 | 6 | U12 | `" 11684"` | `"  9208"` |

The two 6-character numeric regions U03/U04 are distinct from the four
adjacent digits in U05. U05 might contain two 2-character fields, but its
4-character region is retained without forcing that interpretation.

Likewise, `6.310.657` spans U09 and U10: the candidate extraction yields
`6.3` and `10.657`. The latter might itself contain a status character and
`0.657`; it must not automatically become a Mach number. This research
establishes the region's position, not its final semantic split.

Across the measured corpus, U06 was `++++++`; U07 was ` 61`, ` 71`, or `101`.
The marker and plus signs are literal payload content, not an error display.
Slash-filled slots also occur in related fragments and must be preserved
as sent rather than converted to zero.

### 5.6 What the changing values suggest, and what remains unproved

| Observation | Working hypothesis | What would verify it |
|---|---|---|
| U01/U02 are paired; earlier `CLMB` bodies rise, `DESC` bodies fall, and `CRS ` examples are comparatively steady. | Height-related measurements are plausible. | Matching parameter names, scales, and a contemporaneous independent reference. No units are assigned here. |
| U03/U04 are paired and differ between the two target records. | Two similar channels, possibly from paired aircraft systems. | The actual parameter list; paired numbers alone do not identify engines or percentages. |
| U08/U09 have signed/decimal-looking values. | Some measured or derived engineering quantities. | Their definitions and calibration. A negative number is not sufficient to identify temperature. |
| U10 begins with `1` in these samples. | A combined flag/value region is possible. | A layout explaining whether it is one field or several. |
| The initial two digits advance by five modulo 60. | A seconds-like sample counter. | Timing specification or a complete report with explicit sample timestamps. |

The earlier conclusion can now be made more specific: **these are partial
records of a repeated 80-character numeric-report family**, not just
unstructured numbers. A reliable semantic decode still requires an exact
parameter dictionary. In particular, this document does not label `20999`
as feet, `79` as an engine percentage, or `-16.0` as degrees Celsius.

### 5.7 Comparison against the researched public structures

| Candidate family | Match to D17E/D18G? | Reason |
|---|---|---|
| Local PNM sample family | **Strong structural match** | Same marker, width, counter behavior, padding, and numeric regions as header-bearing local examples. |
| Airbus `/REP...` or `Rnn/A3xxnn` ACMS | No family-specific header established | General ACMS purpose is related; the observed syntax is different. |
| FMC POS/FPN/PRG/PWI | No | No matching message identifier, information-element structure, or demonstrated application checksum. |
| ADS-C/CPDLC ARINC-622 | No | No matching address/IMI/binary envelope. |
| Media Advisory | No | Does not match the version/state/link/time structure. |
| OOOI short reports | No | Different labels and payload structure. |
| Versioned AMDAR reports | Not established | No matching version-specific header and parameter dictionary found. |
| MIAM/OHMA | No framing match found | Printable repeated sample layout rather than a recognized application envelope. |

## 6. Cross-checks and source disagreements

### Checksums provide a useful positive control

The research independently recomputed the FMC application checksums using the
algorithm in the pinned public helper, after stripping the four-character
H1 sublabel framing and excluding the last four hex characters from the input:

| Fixed reference line | Report | Received checksum | Recomputed |
|---|---|---|---|
| 65 | 9V-SWH FMC POS | C928 | C928 |
| 286 | N776AN FMC POS | 16D8 | 16D8 |
| 444 | G-RAES FMC PRG | 61F3 | 61F3 |

All three matched the nibble-reversed CRC-16/IBM-SDLC variant; the tested
GENIBUS alternative did not match these three. These are application checksums,
separate from the decoder's radio-frame parity/error reporting.
[Algorithm source][ts-fmc]. No equivalent application-checksum layout was
identified for the PNM fragments.

### Similar coordinate strings can require different conversions

For the matching FMC POS profile, `N43253W070365` means 43°25.3′ N,
70°36.5′ W, or approximately **43.421667°, -70.608333°**. In the same aircraft's
nearby `SB0122` report at reference line 289, the visible numbers `43421` and
`-070609` are consistent with that area. This is a local consistency check,
not a complete schema for SB0122.

Some older community notes treat similar POS strings as thousandths of a
degree. The inspected current TypeScript FMC helper instead explicitly uses
degrees/decimal minutes. Conversely, its particular six/seven-digit FST
profile uses decimal degrees. The inspected Go FST parser applies a different
conversion approach for its coordinate variants. These differences must be
resolved with exact syntax and real examples before adopting a parser.
[FMC helper][ts-fmc], [coordinate routines][ts-coordinates],
[FST implementation][ts-fst], [independent FST parser][go-fst].

The Airframes DFB research page is also a placeholder, not a field map. Its
brief “Digital Flight Bag” description is not used as the meaning of the DF
sublabel; EUROCONTROL supplies the relevant flight-data-acquisition meaning.
[Research note][dfb-notes], [primary technical source][eurocontrol].

## 7. Consequences for implementation and UI design

1. **Use specific profiles.** Dispatch on label, sublabel, application marker,
   report identifier, and verified layout/configuration. Airline and aircraft
   metadata help choose candidates but are not enough by themselves.
2. **Separate structural and semantic success.** Recognizing 80-character
   records is a real result; displaying them as calibrated flight parameters
   is a different claim.
3. **Retain raw content.** Store the source file/line, timestamp, aircraft,
   message number, original decoded text, and derived normalization steps.
   The JSON is decoded-message evidence, not an I/Q recording of the signal.
4. **Attach evidence per field.** Record raw slice, candidate profile/version,
   confidence, and source. Unknown units remain unknown.
5. **Treat missing fragments explicitly.** Preserve gaps and duplicates;
   require appropriate identity/time windows when sequence numbers wrap or
   are reused. Receiving the final block does not prove a complete report.
6. **Keep times distinct.** Reception time, application time, header time,
   and a possible sample counter are separate values. Show Eastern for the
   user, retaining UTC and the original encoded fields.
7. **Offer a useful experimental view.** For this family, show a fixed-width
   inspector with candidate U-slots, their raw strings, and a report-gap
   indicator. Reserve maps, engineering units, and fault severity for
   supported interpretations.

An appropriate derived result for these two blocks would identify a profile
such as `local-pnm-sample80-v0`, mark it **structural**, and preserve U01–U12
as strings with no physical units. That profile name is a project proposal,
not a transmitted avionics identifier.

## 8. What is needed for a verified PNM semantic decoder

- Capture a complete A-to-final report from the same family and retain the
  header, without interrupting the existing receiver.
- Obtain a legitimately public or owner-supplied report definition matching
  the relevant airline/avionics configuration. Useful evidence would include
  parameter mnemonics, widths, units, scaling, status/sentinel definitions,
  and trigger/sample timing rules.
- Confirm what `PNM4G941` identifies; do not assume it is a model number,
  report title, or software revision from its appearance alone.
- Validate at least one independent value and its timestamp against a known
  reference, then test the full field map across several aircraft/reports.
- Retain counterexamples and unresolved variants. A fit to two fragments is
  not adequate validation of a fleet-wide schema.

No authoritative PNM parameter definition was found in this research. The
public Airframes DFB notes have no numeric schema; the inspected TypeScript
plugins have no DFB-specific decoder; and the inspected Go ACMS recognizers
describe other header families. Those are scoped findings, not a claim that
all public or airline-held documentation has been exhausted.

## Appendix A. Frozen input prefixes

Only the already authorized October 12 reference fixture is versioned as a
full raw snapshot. The following other live files were read locally; no
additional full reception logs were added to Git. For reproducing the measured
corpus, read exactly the first listed number of bytes and verify its SHA-256.

| File under `outputs/acars-macos-arm64/data/` | Lines | Prefix bytes | SHA-256 of prefix |
|---|---:|---:|---|
| `acars_20261011.jsonl` | 149 | 54792 | `9d33a3884d05bfa872af667cf340e78f6e8447e567cb8ca88f20b38dc332689f` |
| `acars_20261012.jsonl` | 489 | 190370 | `b08e009497dc2cb30435237e22c509b97fb242f50fa3d90d8142dbbf6fde9a03` |
| `acars_20261013.jsonl` | 547 | 198028 | `a6cfe729b9dc173cfc4d16db7720b1d5715390b493a906bb2053a5feb4f8777b` |
| `acars_20261014.jsonl` | 598 | 232329 | `f24e685e67d87e4ad7578371407501c3c101a4ca15a5a0452d7caebe7f31576a` |
| `acars_20261015.jsonl` | 83 | 33421 | `3d587ec74ef4f386d74007793f5225de3df0ea5ec0ad7b439c1d8e6bb2e86c5b` |

The fixed design fixture has 478 records, so it intentionally differs from the
489-record October 12 live-file prefix used for this broader analysis.

## Appendix B. Reproduce the structural measurements

Run the following from the repository root. It uses only the Python standard
library, reads the recorded prefixes, and prints counts. It does not open the
SDR, alter the files, or attempt semantic parameter decoding.

```python
from collections import Counter
import json
from pathlib import Path
import re

sizes = {
    "20261011": 54792,
    "20261012": 190370,
    "20261013": 198028,
    "20261014": 232329,
    "20261015": 33421,
}
marker = re.compile(r"([0-5][0-9])11-00001100")
widths, increments = Counter(), Counter()
header_widths = Counter()
unique = set()
for day, size in sizes.items():
    path = Path("outputs/acars-macos-arm64/data") / f"acars_{day}.jsonl"
    with path.open("rb") as stream:
        raw = stream.read(size)
    for line in raw.splitlines():
        record = json.loads(line)
        text = record.get("text", "")
        if not text.startswith("#DFB"):
            continue
        body = text[4:].replace("\r", "").replace("\n", "")
        matches = list(marker.finditer(body))
        if body.startswith("PNM4G941") and matches:
            header_widths[matches[0].start()] += 1
        for left, right in zip(matches, matches[1:]):
            row = body[left.start():right.start()]
            widths[len(row)] += 1
            increments[(int(right[1]) - int(left[1])) % 60] += 1
            unique.add((record["tail"], record["flight"],
                        record["msgno"][:3], row))
print("Widths:", dict(widths))
print("Counter increments:", dict(increments))
print("Header widths:", dict(header_widths))
print("Distinct observations:", len(unique))
```

Expected output for these exact prefixes:

```text
Widths: {80: 141}
Counter increments: {5: 141}
Header widths: {63: 9}
Distinct observations: 138
```

## Source links

The links below resolve the references throughout the document. Manufacturer
publications describe capabilities and customization; public parser code
describes implementation choices; local measurements are our own analysis.

[sae618]: https://saemobilus.sae.org/standards/arinc618-9-618-9-air-ground-character-oriented-protocol-specification
[sae620]: https://saemobilus.sae.org/standards/arinc620-10-620-10-datalink-ground-system-standard-interface-specification-dgss
[eurocontrol]: https://www.eurocontrol.int/sites/default/files/2025-07/eurocontrol-datalink-performance-and-capacity-analysis-v1-1.pdf
[teledyne-ags]: https://www.teledynecontrols.com/en-us/Product%20Brochures/Teledyne%20AGS%20Brochure.pdf
[honeywell-aoc]: https://aerospace.honeywell.com/content/dam/aerobt/en/documents/landing-pages/brochures/N61-2460-000-001-HON-ATSU-bro.pdf
[wmo-amdar]: https://community.wmo.int/site/knowledge-hub/programmes-and-initiatives/aircraft-based-observations/amdar-observing-system-description
[bea-first]: https://bea.aero/fileadmin/documents/docspa/2009/f-cp090601e1.en/pdf/f-cp090601e1.en.pdf
[hoka-labels]: https://www.hoka.it/oldweb/tech_info/systems/acarslabel.htm
[lib-readme]: https://github.com/szpajder/libacars
[lib-arinc]: https://github.com/szpajder/libacars/blob/master/libacars/arinc.c
[lib-media]: https://github.com/szpajder/libacars/blob/master/libacars/media-adv.c
[acars-label]: https://github.com/f00b4r0/acarsdec/blob/cbaa28c4173fc1529a01ab50708e29d12d09a644/label.c
[acars-output]: https://github.com/f00b4r0/acarsdec/blob/cbaa28c4173fc1529a01ab50708e29d12d09a644/output.c
[research-root]: https://github.com/airframesio/acars-message-documentation/tree/d2a44817ae0a059603c816ae737b02e7730983bd
[ts-root]: https://github.com/airframesio/acars-decoder-typescript/tree/b5107ffa7da28462eb80475bd300080c94be8841
[go-root]: https://github.com/plane-watch/acars-parser/tree/16d30da6bd7c7ac86403a207cd8fca59bf29b390
[ts-fmc]: https://github.com/airframesio/acars-decoder-typescript/blob/b5107ffa7da28462eb80475bd300080c94be8841/lib/utils/arinc_702_helper.ts
[ts-coordinates]: https://github.com/airframesio/acars-decoder-typescript/blob/b5107ffa7da28462eb80475bd300080c94be8841/lib/utils/coordinate_utils.ts
[ts-fst]: https://github.com/airframesio/acars-decoder-typescript/blob/b5107ffa7da28462eb80475bd300080c94be8841/lib/plugins/Label_15_FST.ts
[ts-agfsr]: https://github.com/airframesio/acars-decoder-typescript/blob/b5107ffa7da28462eb80475bd300080c94be8841/lib/plugins/Label_4T_AGFSR.ts
[ts-autpos]: https://github.com/airframesio/acars-decoder-typescript/blob/b5107ffa7da28462eb80475bd300080c94be8841/lib/plugins/Label_16_AUTPOS.ts
[go-progress]: https://github.com/plane-watch/acars-parser/blob/16d30da6bd7c7ac86403a207cd8fca59bf29b390/internal/parsers/h1/progress.go
[go-acms]: https://github.com/plane-watch/acars-parser/blob/16d30da6bd7c7ac86403a207cd8fca59bf29b390/internal/parsers/acmsreport/grok.go
[go-acms-parser]: https://github.com/plane-watch/acars-parser/blob/16d30da6bd7c7ac86403a207cd8fca59bf29b390/internal/parsers/acmsreport/parser.go
[go-label16]: https://github.com/plane-watch/acars-parser/blob/16d30da6bd7c7ac86403a207cd8fca59bf29b390/internal/parsers/label16/grok.go
[go-h1]: https://github.com/plane-watch/acars-parser/blob/16d30da6bd7c7ac86403a207cd8fca59bf29b390/internal/parsers/h1/grok.go
[go-fst]: https://github.com/plane-watch/acars-parser/blob/16d30da6bd7c7ac86403a207cd8fca59bf29b390/internal/parsers/fst/parser.go
[jetstar-dat]: https://github.com/airframesio/acars-message-documentation/blob/d2a44817ae0a059603c816ae737b02e7730983bd/research/2L/DAT-Jetstar.md
[qantas-notes]: https://github.com/airframesio/acars-message-documentation/blob/d2a44817ae0a059603c816ae737b02e7730983bd/research/H1/Qantas.md
[dfb-notes]: https://github.com/airframesio/acars-message-documentation/blob/d2a44817ae0a059603c816ae737b02e7730983bd/research/H1/DFB.md
