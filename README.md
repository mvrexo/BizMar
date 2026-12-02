# BizMar – Business Management & Analytics Dashboard

BizMar is a web-based business management and analytics dashboard
developed using Python and Streamlit. It helps small business owners
manage daily business operations, monitor sales performance and
understand business trends through interactive visualizations.

## Key Features

- **Dashboard & Analytics** – Monitor sales, revenue, gross profit
  and business performance.
- **Order Management** – Create, update and track customer orders.
- **Customer Management** – Maintain customer records.
- **Product Management** – Manage product information, pricing and costs.
- **Payment Tracking** – Record payments and monitor outstanding balances.
- **Production Monitoring** – Track order deadlines and production status.
- **Business Intelligence** – Explore sales trends, product performance
  and customer insights.
- **Reports** – Generate business reports for further analysis.
- **User Interface** – Responsive interface with Light and Dark themes
  and English and Bahasa Melayu support.

## Owner authentication

BizMar uses Supabase email/password authentication only. The account must have
a confirmed email matching `OWNER_EMAIL`. Google Sign-In, OAuth callbacks and
Streamlit native authentication are not used. The SQLite authentication-mode
environment variable does not enable an alternative login path.

Configure these values in the deployment's secret manager (placeholders below
are not credentials):

```toml
SUPABASE_URL = "https://<approved-project-ref>.supabase.co"
SUPABASE_ANON_KEY = "<publishable-or-anon-key>"
OWNER_EMAIL = "<verified-owner-email>"

[BIZMAR_AUTH_DEPLOYMENT]
mode = "production"
approved_supabase_url = "https://<approved-project-ref>.supabase.co"
```

The approved URL must exactly identify the configured canonical HTTPS Supabase
project. Missing or malformed configuration fails closed. Do not add privileged
service-role keys or use browser-origin/environment flags to bypass validation.
Enable email/password authentication and provision the verified owner in
Supabase. Disable the Google provider if no other application uses it, and
review/revoke obsolete Google sessions separately. Remove obsolete Streamlit
`[auth]` settings; Google credentials and cookie secrets are unnecessary.

Local/UAT uses `[BIZMAR_AUTH_DEPLOYMENT]` with only `mode = "local-uat"`, the
existing dedicated-project endpoint policy and production denial list. Offline
preflight also retains the isolated database checks, required development admin
password strength check and explicit owner endpoint approval. Its approval file
contains `environment = "dedicated-uat"`,
`owner_attests_no_production_data_access = true`, and `approved_supabase_url`;
Google client/cookie approval fields are no longer accepted. Do not commit secrets.

Tokens persist in Streamlit Session State and refresh through Supabase. A new
browser connection or process restart can require login again; this does not
provide a persistent browser login cookie. Logout clears the local session even
if Supabase revocation is temporarily unavailable. Live production credentials
and provider configuration must be verified separately from offline tests.

## Technology Stack

| Category | Technologies |
|---|---|
| Programming Language | Python |
| Web Framework | Streamlit |
| Database | SQLite |
| Data Analysis | Pandas |
| Data Visualization | Plotly |
| Authentication | Supabase Auth |
| Version Control | Git & GitHub |

## Project Structure

```text
BizMar/
├── app.py
├── requirements.txt
├── sqlite_db.py
├── assets/
├── styles/
├── tests/
└── .streamlit/
