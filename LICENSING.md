# Licensing

This note explains what BuildMetric's licences mean in practice. It is not legal advice: before
selling BuildMetric, or hosting it for clients, have a lawyer read it with you.

## In short

| How BuildMetric is used | What the licences ask |
|---|---|
| **A.** On your own computer (`BuildMetric.bat`, or `buildmetric serve` on `127.0.0.1`), including showing it to someone in person on your screen | Nothing more. |
| **B.** Anyone other than you uses it over a network: a hosted copy, a Cloudflare Tunnel, `--host 0.0.0.0` on an office network | The GNU AGPL v3 of PyMuPDF applies: see [B](#b-others-use-it-over-a-network). |
| **C.** Anyone is given a copy: a zip, an installer, a Docker image, a copy of the repository for their own use | The GNU AGPL v3 of PyMuPDF applies: see [C](#c-giving-someone-a-copy). |

## BuildMetric's own code

`LICENSE`: Copyright (c) 2026 ayushprakash1010-jpg. All rights reserved. No open-source licence
is granted for now; the choice is left for later (if BuildMetric is sold, or released). The holder
is the author's GitHub user name; a full legal name can replace it in `LICENSE` and in
`OWN_NOTICE` in `src/buildmetric/licences/__init__.py`.

## Third-party software

`THIRD_PARTY_LICENSES.md` lists every package BuildMetric runs on, with its version, its licence
and the full texts the package ships. It is generated (`uv run python -m buildmetric.licences
--write`) and `tests/test_licences.py` fails when it is out of date, when a new package has not
been reviewed, or when a package's licence changes on an upgrade.

Almost all of them are under permissive licences (MIT, BSD, Apache-2.0, PSF): they ask only that
their notice go with any copy given to someone. The exceptions:

- **PyMuPDF** (reads and renders PDF drawings, converts DXF, draws the marked-up PDF): the GNU
  Affero General Public License v3, or a commercial licence bought from Artifex. This is the one
  that matters, below.
- **Shapely** ships the GEOS library (LGPL-2.1) as a separate library file. Used unchanged, as
  shipped, it asks only for its notice and that a user can replace that file; keep it as the
  separate file it is.
- **NumPy** ships OpenBLAS, which contains the GCC runtime (GPL-3.0 with the GCC Runtime Library
  Exception). The exception lets it be shipped inside any program.
- **fontTools** includes fonts for its own tests (SIL Open Font License); BuildMetric never uses
  them, and the licence lets them be shipped with any software.
- The optional **hosted extra** (`uv sync --extra hosted`, M10d: the PostgreSQL driver pg8000 and
  the S3 client boto3) is permissive throughout, but for one file inside botocore: Mozilla's list
  of trusted certificate authorities (`cacert.pem`, MPL-2.0), an unmodified data file the
  licence lets be shipped as it is. Running BuildMetric on your own computer never installs it.

Programs BuildMetric can start but does not include: Tesseract OCR (Apache-2.0, optional), and an
optional external DWG converter (ODA File Converter or LibreDWG `dwg2dxf`, M10h), both run
separately and never shipped with BuildMetric.

## What the GNU AGPL v3 of PyMuPDF means

The AGPL's duties start in two cases: when a copy is given to someone (conveying), and when people
use a modified program over a network. Artifex, PyMuPDF's owner, reads it broadly: an application
that uses PyMuPDF and is offered to others as a service must offer them its complete source code
under the AGPL, or have a commercial licence. The cases below follow that cautious reading.

### A. On your own computer

Running BuildMetric on your computer, for your own work, and showing it to someone in person, asks
nothing: no copy is given and nobody else uses it over a network. A remote meeting where only you
use BuildMetric and share your screen is the same: the others watch, they do not use the program.

### B. Others use it over a network

As soon as someone other than you uses BuildMetric through a network (they log in to a hosted
copy, open it through a tunnel, or reach it on an office network), choose one of these before
they do:

1. **Release BuildMetric's source under the GNU AGPL v3** for that copy, and offer every user the
   complete source of the exact version running, at no charge, from inside the app
   (`BUILDMETRIC_SOURCE_URL` shows a link on the About page for this). This is free, but it is a
   licensing decision for BuildMetric itself: the released version stays AGPL for anyone who
   receives it.
2. **Buy a commercial licence for PyMuPDF from Artifex.** BuildMetric's own code can then stay
   "all rights reserved".
3. **Replace PyMuPDF** with permissively licensed libraries (M10b — skipped; not built).

Until one of these is chosen, a hosted copy is for you alone (the sign-in of M10e keeps others
out), and demos to others are given as in case A. Giving someone else an account
(`buildmetric user add`, or **Users** in the app) is the moment case B begins.

### C. Giving someone a copy

Giving anyone a copy of BuildMetric (a zip, an installer, a Docker image, the repository for their
own use) conveys PyMuPDF with it. The AGPL then asks for the complete source of the whole
application to be offered to them under the AGPL, together with the licence texts; or for a
commercial licence from Artifex. Until that is decided, do not give copies away.

## Client drawings and data

- Real client drawings, estimates and workbooks stay on your computer. They are never committed:
  real project data lives in `benchmarks/private/` and `data/`, both git-ignored.
- A hosted demo uses synthetic or public drawings only, unless a client has agreed in writing to
  their drawings being uploaded to it.
- `buildmetric storage migrate` copies a whole data folder, drawings included, into the hosted
  stores. It shows what it would copy and copies nothing without `--yes`: run it only on a data
  folder whose drawings may leave your computer.
- A backup (`buildmetric storage backup`) holds client drawings, estimates and workbooks; a full
  one also holds every user account with its password hash, the audit logs and the consultant
  memory. Keep backups where the data itself may be kept, never in the repository or anywhere
  shared.
- The consultant memory (`data/memory/`, or the hosted stores) keeps what people remembered from
  their projects: BOQ descriptions (sums of money blanked), room names, door and window tags and
  sizes, layer names, words quoted from general notes, and the names of the projects they came
  from. Everyone signed in sees a consultant's conventions and their history; the projects are named
  only to those who may open them. It is derived from client drawings: it stays where they may stay, and it is
  never sent anywhere (code proposes from it; no AI is asked).
- The optional AI helper is off for every project until its owner allows it there. Then, when a
  person starts it, it sends Google's Gemini service pictures of parts of the drawings (title blocks
  and names printed there included), the words of general notes, BOQ descriptions, room names and
  layer names; only when a person asks the AI to check the project, each BOQ item with the
  quantities and line statuses BuildMetric computed for it; and, for each question a person asks
  the copilot, an overview of the project (levels, rooms, openings, BOQ items with their totals,
  the check's findings) with what the question names (model entries, takeoff lines with their
  dimensions and quantities, rules, drawings as read) and the conversation's last answers, as
  text only. The project keeps the conversations. Started for an estimate, the blocks' runs take
  each other's answers to the same question (sending it once), so they send nothing more. Never
  rates, amounts, an agreement's
  quantities or priced sheets (a scan only once a person confirmed it shows none). With a free
  key, Google may use what is sent to improve its products, and people may read it: allow it for
  a client's drawings only with the written permission of the design consultant or the owner.
  `BUILDMETRIC_AI=off` turns it off for a whole server.
