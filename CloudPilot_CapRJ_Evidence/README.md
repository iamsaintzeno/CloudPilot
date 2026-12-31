# CloudPilot Cap RJ evidence

This folder packages Cap RJ's browser screenshots with normalized filenames so the CloudPilot team can review them from the project repository.

## Evidence notes

- `01` through `03` show responsive-layout captures at desktop, tablet, and mobile viewport sizes. Fixture preview is on in these captures, so their incident data is synthetic.
- `04` shows the live dashboard with fixture preview off. At capture time, both services display **Unknown** with no probe recorded, and the incident list is empty.
- `05` shows the dashboard while the backend is unavailable. The browser reports a fetch `NetworkError`; no incidents are listed.
- `06` retains the supplied “Backend Recovery” filename, but the screenshot itself shows the Vite console and a `favicon.ico` 404. It does not show a successful backend response or recovery, so it should not be cited as proof of recovery.
- `07` through `10` are fixture-preview examples. They demonstrate UI states only and are not live incident or recovery evidence. `07` shows the recovered fixture report and its audit entry; `08` and `09` show the expected missing-report-fixture message.

## Screenshots

### 01. Desktop responsive view

![Desktop responsive view](01_Desktop_Responsive.png)

### 02. Tablet responsive view

![Tablet responsive view](02_Tablet_Responsive.png)

### 03. Mobile responsive view

![Mobile responsive view](03_Mobile_Responsive.png)

### 04. Live dashboard

![Live dashboard with no recorded probes or incidents](04_Live_Dashboard.png)

### 05. Backend unavailable

![Dashboard showing API fetch errors while the backend is unavailable](05_Backend_Unavailable.png)

### 06. Supplied backend recovery capture

![Supplied capture labeled backend recovery; it shows the Vite console and favicon 404](06_Backend_Recovery.png)

### 07. Recovered fixture and report

![Recovered synthetic fixture with report and audit entry](07_Fixture_Recovered.png)

### 08. Needs-review fixture

![Needs-review synthetic fixture with no report fixture available](08_Fixture_Needs_Review.png)

### 09. Detected fixture

![Detected synthetic fixture with evidence and investigation control](09_Fixture_Detected.png)

### 10. Awaiting-approval fixture

![Awaiting-approval synthetic fixture with proposal details](10_Fixture_Awaiting_Approval.png)
