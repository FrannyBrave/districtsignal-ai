BEGIN TRANSACTION;
CREATE TABLE api_calls (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    service     TEXT NOT NULL,                       -- hubspot
    method      TEXT NOT NULL,
    path        TEXT NOT NULL,                       -- record IDs replaced by {id}
    status_code INTEGER,                             -- NULL when no response arrived (timeout / network)
    latency_ms  INTEGER,
    attempt     INTEGER NOT NULL,
    error       TEXT,
    created_at  TEXT NOT NULL
);
INSERT INTO "api_calls" VALUES(1,'hubspot','PATCH','/crm/objects/2026-09/companies/{id}',200,509,1,NULL,'2026-12-04T15:44:40+00:00');
INSERT INTO "api_calls" VALUES(2,'hubspot','POST','/crm/objects/2026-09/companies/search',200,240,1,NULL,'2026-12-04T15:44:40+00:00');
INSERT INTO "api_calls" VALUES(3,'hubspot','POST','/crm/objects/2026-09/companies',201,493,1,NULL,'2026-12-04T15:44:41+00:00');
INSERT INTO "api_calls" VALUES(4,'hubspot','POST','/crm/objects/2026-09/notes',201,403,1,NULL,'2026-12-04T15:44:41+00:00');
INSERT INTO "api_calls" VALUES(5,'hubspot','POST','/crm/objects/2026-09/tasks',201,464,1,NULL,'2026-12-04T15:44:42+00:00');
INSERT INTO "api_calls" VALUES(6,'hubspot','GET','/crm/objects/2026-09/companies/{id}',200,294,1,NULL,'2026-12-04T15:44:53+00:00');
INSERT INTO "api_calls" VALUES(7,'hubspot','GET','/crm/objects/2026-09/companies/{id}',200,175,1,NULL,'2026-12-04T15:44:53+00:00');
INSERT INTO "api_calls" VALUES(8,'hubspot','GET','/crm/objects/2026-09/companies/{id}',200,185,1,NULL,'2026-12-04T15:44:53+00:00');
INSERT INTO "api_calls" VALUES(9,'hubspot','GET','/crm/objects/2026-09/companies/{id}',200,200,1,NULL,'2026-12-04T15:44:53+00:00');
CREATE TABLE crm_actions (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    dedupe_key         TEXT NOT NULL UNIQUE,          -- one action per intent, so re-planning never duplicates
    action_type        TEXT NOT NULL CHECK (action_type IN ('create_company','update_company','create_note','create_task')),
    district_id        TEXT NOT NULL REFERENCES districts(id),
    signal_id          INTEGER REFERENCES signals(id),
    hubspot_company_id TEXT,                          -- NULL until a create_company dependency has run
    depends_on         INTEGER REFERENCES crm_actions(id),
    payload            TEXT NOT NULL,                 -- JSON: exactly what will be sent, frozen for review
    route              TEXT NOT NULL,
    routing_reason     TEXT NOT NULL,
    status             TEXT NOT NULL CHECK (status IN ('pending_approval','approved','rejected','succeeded','failed',
                                                        'needs_reconciliation')),
    attempts           INTEGER NOT NULL DEFAULT 0,
    last_error         TEXT,
    hubspot_object_id  TEXT,
    reviewed_by        TEXT,
    reviewed_at        TEXT,
    review_note        TEXT,
    created_at         TEXT NOT NULL,
    executed_at        TEXT
);
INSERT INTO "crm_actions" VALUES(1,'update_company:SYN-AZ-0001:country','update_company','SYN-AZ-0001',NULL,'376515002048',NULL,'{"properties": {"country": "United States"}}','account_owner','Fill blank HubSpot fields from district data (existing values are never overwritten).','succeeded',2,NULL,'376515002048','reviewer-cc23dd','2026-12-04T08:36:25+00:00','Authorized controlled test writes against dev account','2026-12-04T08:36:06+00:00','2026-12-04T15:44:40+00:00');
INSERT INTO "crm_actions" VALUES(2,'note:signal:1','create_note','SYN-AZ-0001',1,'376515002048',NULL,'{"body_html": "<p><strong>[SYNTHETIC TEST DATA]</strong></p><p><strong>DistrictSignal buying signal: rfp</strong> (score 89/100, hot)</p><p>The district is soliciting proposals for a K-5 literacy curriculum with an integrated formative assessment platform, teacher professional development, and a principal data dashboard.</p><ul><li>Reference: RFP 2027-014</li><li>Deadline: 2027-01-15</li><li>Value: $1,200,000</li><li>Funding: n/a</li></ul><p>Evidence: \u201cProposals are due January 15, 2027 at 2:00 PM local time.\u201d</p><p>Why this score:</p><ul><li>Relevance 40/40: core product fit (assessment, literacy_curriculum).</li><li>Urgency 22/30: deadline 2027-01-15 is 42 days away (\u226490).</li><li>Fit +15: stated value $1,200,000.</li><li>Fit +7: enrollment 18,400.</li><li>Fit +5: district is an existing HubSpot account.</li><li>Total 89/100 \u2192 hot.</li></ul>"}','account_owner','Hot signal on an owned account: task to the account owner, due in 1 day(s).','pending_approval',0,NULL,NULL,NULL,NULL,NULL,'2026-12-04T08:36:06+00:00',NULL);
INSERT INTO "crm_actions" VALUES(3,'task:signal:1','create_task','SYN-AZ-0001',1,'376515002048',NULL,'{"subject": "[SYNTHETIC] Follow up: rfp \u2013 Westbrook Unified School District", "body": "The district is soliciting proposals for a K-5 literacy curriculum with an integrated formative assessment platform, teacher professional development, and a principal data dashboard.\nScore 89/100 (hot). Hot signal on an owned account: task to the account owner, due in 1 day(s).", "due": "2026-12-05T15:00:00+00:00", "priority": "HIGH", "owner_id": "owner-6b3a2a"}','account_owner','Hot signal on an owned account: task to the account owner, due in 1 day(s).','pending_approval',0,NULL,NULL,NULL,NULL,NULL,'2026-12-04T08:36:06+00:00',NULL);
INSERT INTO "crm_actions" VALUES(4,'create_company:SYN-GA-0005','create_company','SYN-GA-0005',NULL,NULL,NULL,'{"properties": {"name": "Lakeshore County Schools", "domain": "lakeshore.example", "city": "Savannah", "state": "Georgia", "industry": "PRIMARY_SECONDARY_EDUCATION"}}','new_account','Hot signal on a district not in HubSpot: create the account and assign follow-up to the default owner.','succeeded',2,NULL,'376965617396','reviewer-cc23dd','2026-12-04T08:36:25+00:00','Authorized controlled test writes against dev account','2026-12-04T08:36:06+00:00','2026-12-04T15:44:41+00:00');
INSERT INTO "crm_actions" VALUES(5,'note:signal:5','create_note','SYN-GA-0005',5,'376965617396',4,'{"body_html": "<p><strong>[SYNTHETIC TEST DATA]</strong></p><p><strong>DistrictSignal buying signal: budget_allocation</strong> (score 71/100, hot)</p><p>The district approved $2.3 million from its FY2027 budget for digital learning, covering a K-12 reading assessment and progress monitoring system, a Chromebook refresh, and instructional technology coaching.</p><ul><li>Reference: n/a</li><li>Deadline: not stated</li><li>Value: $2,300,000</li><li>Funding: FY2027 budget</li></ul><p>Evidence: \u201capproved $2.3 million from its FY2027 budget for digital learning\u201d</p><p>Why this score:</p><ul><li>Relevance 40/40: core product fit (assessment).</li><li>Urgency 6/30: no dated deadline stated.</li><li>Fit +15: stated value $2,300,000.</li><li>Fit +10: enrollment 22,800.</li><li>Fit +0: district is not yet in HubSpot.</li><li>Total 71/100 \u2192 hot.</li></ul>"}','new_account','Hot signal on a district not in HubSpot: create the account and assign follow-up to the default owner.','succeeded',1,NULL,'433882707650','reviewer-cc23dd','2026-12-04T08:36:25+00:00','Authorized controlled test writes against dev account','2026-12-04T08:36:06+00:00','2026-12-04T15:44:41+00:00');
INSERT INTO "crm_actions" VALUES(6,'task:signal:5','create_task','SYN-GA-0005',5,'376965617396',4,'{"subject": "[SYNTHETIC] Follow up: budget_allocation \u2013 Lakeshore County Schools", "body": "The district approved $2.3 million from its FY2027 budget for digital learning, covering a K-12 reading assessment and progress monitoring system, a Chromebook refresh, and instructional technology coaching.\nScore 71/100 (hot). Hot signal on a district not in HubSpot: create the account and assign follow-up to the default owner.", "due": "2026-12-06T15:00:00+00:00", "priority": "HIGH", "owner_id": "owner-6b3a2a"}','new_account','Hot signal on a district not in HubSpot: create the account and assign follow-up to the default owner.','succeeded',1,NULL,'433880662742','reviewer-cc23dd','2026-12-04T08:36:25+00:00','Authorized controlled test writes against dev account','2026-12-04T08:36:06+00:00','2026-12-04T15:44:42+00:00');
INSERT INTO "crm_actions" VALUES(7,'update_company:SYN-CO-0002:country','update_company','SYN-CO-0002',NULL,'376884264677',NULL,'{"properties": {"country": "United States"}}','account_owner','Fill blank HubSpot fields from district data (existing values are never overwritten).','pending_approval',0,NULL,NULL,NULL,NULL,NULL,'2026-12-04T08:36:06+00:00',NULL);
INSERT INTO "crm_actions" VALUES(8,'note:signal:2','create_note','SYN-CO-0002',2,'376884264677',NULL,'{"body_html": "<p><strong>[SYNTHETIC TEST DATA]</strong></p><p><strong>DistrictSignal buying signal: grant_award</strong> (score 70/100, hot)</p><p>The district was awarded an $850,000 state Math Acceleration Grant to fund adaptive math intervention software, tutoring, and teacher coaching in its middle schools.</p><ul><li>Reference: n/a</li><li>Deadline: 2027-06-30</li><li>Value: $850,000</li><li>Funding: Colorado Department of Education Math Acceleration Grant</li></ul><p>Evidence: \u201cFunds must be obligated by June 30, 2027 and will support adaptive math intervention software, tutoring, and teacher coaching across the district&#x27;s middle schools.\u201d</p><p>Why this score:</p><ul><li>Relevance 40/40: core product fit (intervention).</li><li>Urgency 8/30: deadline 2027-06-30 is 208 days away.</li><li>Fit +10: stated value $850,000.</li><li>Fit +7: enrollment 9,200.</li><li>Fit +5: district is an existing HubSpot account.</li><li>Total 70/100 \u2192 hot.</li></ul>"}','account_owner','Hot signal on an owned account: task to the account owner, due in 2 day(s).','pending_approval',0,NULL,NULL,NULL,NULL,NULL,'2026-12-04T08:36:06+00:00',NULL);
INSERT INTO "crm_actions" VALUES(9,'task:signal:2','create_task','SYN-CO-0002',2,'376884264677',NULL,'{"subject": "[SYNTHETIC] Follow up: grant_award \u2013 Summit Valley Public Schools", "body": "The district was awarded an $850,000 state Math Acceleration Grant to fund adaptive math intervention software, tutoring, and teacher coaching in its middle schools.\nScore 70/100 (hot). Hot signal on an owned account: task to the account owner, due in 2 day(s).", "due": "2026-12-06T15:00:00+00:00", "priority": "HIGH", "owner_id": "owner-6b3a2a"}','account_owner','Hot signal on an owned account: task to the account owner, due in 2 day(s).','pending_approval',0,NULL,NULL,NULL,NULL,NULL,'2026-12-04T08:36:06+00:00',NULL);
INSERT INTO "crm_actions" VALUES(13,'update_company:SYN-GA-0005:country','update_company','SYN-GA-0005',NULL,'376965617396',NULL,'{"properties": {"country": "United States"}}','unowned_account','Fill blank HubSpot fields from district data (existing values are never overwritten).','rejected',0,NULL,NULL,'reviewer-29f672','2026-12-04T16:39:02+00:00','Superseded: country and owner set by the authorized direct update on 2026-12-04.','2026-12-04T15:44:53+00:00',NULL);
INSERT INTO "crm_actions" VALUES(20,'note:signal:6','create_note','SYN-GA-0005',6,'376965617396',NULL,'{"body_html": "<p><strong>[SYNTHETIC TEST DATA]</strong></p><p><strong>DistrictSignal buying signal: planned_procurement</strong> (score 59/100, warm)</p><p>The technology department plans to issue an RFP for a K-12 reading assessment and progress monitoring system in the first quarter of 2027.</p><ul><li>Reference: n/a</li><li>Deadline: not stated</li><li>Value: not stated</li><li>Funding: FY2027 budget</li></ul><p>Evidence: \u201cThe technology department will issue an RFP for the assessment system in the first quarter of 2027.\u201d</p><p>Why this score:</p><ul><li>Relevance 40/40: core product fit (assessment, literacy_curriculum).</li><li>Urgency 6/30: no dated deadline stated.</li><li>Fit +3: contract value not stated.</li><li>Fit +10: enrollment 22,800.</li><li>Fit +0: district is not yet in HubSpot.</li><li>Total 59/100 \u2192 warm.</li></ul>"}','unowned_account','Warm signal on an account with no owner: task to the default owner, due in 5 day(s).','pending_approval',0,NULL,NULL,NULL,NULL,NULL,'2026-12-04T15:44:53+00:00',NULL);
INSERT INTO "crm_actions" VALUES(21,'task:signal:6','create_task','SYN-GA-0005',6,'376965617396',NULL,'{"subject": "[SYNTHETIC] Follow up: planned_procurement \u2013 Lakeshore County Schools", "body": "The technology department plans to issue an RFP for a K-12 reading assessment and progress monitoring system in the first quarter of 2027.\nScore 59/100 (warm). Warm signal on an account with no owner: task to the default owner, due in 5 day(s).", "due": "2026-12-09T15:00:00+00:00", "priority": "MEDIUM", "owner_id": "owner-6b3a2a"}','unowned_account','Warm signal on an account with no owner: task to the default owner, due in 5 day(s).','pending_approval',0,NULL,NULL,NULL,NULL,NULL,'2026-12-04T15:44:53+00:00',NULL);
CREATE TABLE districts (
    id                   TEXT PRIMARY KEY,          -- stable district_id (e.g. NCES LEA ID; SYN-* for synthetic)
    name                 TEXT NOT NULL,
    normalized_name      TEXT NOT NULL,
    domain               TEXT,
    city                 TEXT,
    state                TEXT NOT NULL,             -- 2-letter code
    enrollment           INTEGER,
    schools              INTEGER,
    data_provenance      TEXT NOT NULL CHECK (data_provenance IN ('synthetic', 'verified_public')),
    hubspot_company_id   TEXT,
    hubspot_match_method TEXT,
    updated_at           TEXT NOT NULL
, hubspot_owner_id TEXT);
INSERT INTO "districts" VALUES('SYN-AZ-0001','Westbrook Unified School District','westbrook unified school district','westbrook.example','Phoenix','AZ',18400,27,'synthetic','376515002048','domain','2026-12-04T08:15:11+00:00','owner-6b3a2a');
INSERT INTO "districts" VALUES('SYN-CO-0002','Summit Valley Public Schools','summit valley public schools','summitvalley.example','Denver','CO',9200,14,'synthetic','376884264677','domain','2026-12-04T08:15:11+00:00','owner-6b3a2a');
INSERT INTO "districts" VALUES('SYN-TX-0003','Oakridge ISD','oakridge independent school district','oakridgeisd.example','Dallas','TX',31500,42,'synthetic','376917182140','name_state','2026-12-04T08:15:11+00:00','owner-6b3a2a');
INSERT INTO "districts" VALUES('SYN-OR-0004','Cedar Falls School District','cedar falls school district','cedarfalls.example','Eugene','OR',4100,8,'synthetic',NULL,NULL,'2026-12-04T08:15:11+00:00',NULL);
INSERT INTO "districts" VALUES('SYN-GA-0005','Lakeshore County Schools','lakeshore county schools','lakeshore.example','Savannah','GA',22800,33,'synthetic','376965617396','created','2026-12-04T15:44:41+00:00','owner-6b3a2a');
CREATE TABLE documents (
    id              TEXT PRIMARY KEY,               -- doc_id from the source
    content_hash    TEXT NOT NULL,                  -- sha256 of normalized text: exact-duplicate guard
    doc_type        TEXT NOT NULL,
    title           TEXT NOT NULL,
    source_url      TEXT,
    published_date  TEXT,
    data_provenance TEXT NOT NULL,
    status          TEXT NOT NULL,                  -- processed | duplicate_content | failed
    duplicate_of    TEXT,
    model           TEXT,                           -- extraction metrics (NULL when no API call was made)
    input_tokens    INTEGER,
    output_tokens   INTEGER,
    cost_usd        REAL,
    latency_ms      INTEGER,
    processed_at    TEXT NOT NULL
);
INSERT INTO "documents" VALUES('SYN-DOC-001','1a1b18a0c811808d56b66c4ad875c2e5234b3e0e04719d2b3c1bb8407c8fd4d4','rfp','RFP 2027-014: K-5 Literacy Curriculum and Assessment Platform','https://westbrook.example/procurement/rfp-2027-014','2026-11-20','synthetic','processed',NULL,'claude-sonnet-5-5',1732,219,0.005654,3324,'2026-12-04T08:15:15+00:00');
INSERT INTO "documents" VALUES('SYN-DOC-002','191ad6f659f9b5080566af7f572752cd0aef4b2370344dc42ca5a796241d08ad','funding_announcement','Summit Valley awarded $850,000 state grant for middle school math intervention','https://summitvalley.example/news/math-grant','2026-11-28','synthetic','processed',NULL,'claude-sonnet-5-5',1660,250,0.00582,2679,'2026-12-04T08:15:17+00:00');
INSERT INTO "documents" VALUES('SYN-DOC-003','3ad92c197df479e2b67589feb72413496cfcb93fc458e2376dbe082cfe4945b1','rfp','RFP 27-031 Student Nutrition Services Food Supply','https://oakridgeisd.example/purchasing/rfp-27-031','2026-11-25','synthetic','processed',NULL,'claude-sonnet-5-5',1628,215,0.005406,2274,'2026-12-04T08:15:20+00:00');
INSERT INTO "documents" VALUES('SYN-DOC-004','85924235fb0b70f7b194773e461b04a84a592f8f0413578613ffb9421b89160e','rfp','RFP 2027-014 (reposted): K-5 Literacy Curriculum and Assessment Platform','https://westbrook.example/procurement/rfp-2027-014-repost','2026-11-27','synthetic','processed',NULL,'claude-sonnet-5-5',1653,256,0.005866,2776,'2026-12-04T08:15:22+00:00');
INSERT INTO "documents" VALUES('SYN-DOC-005','0e614a476c6db3994c9e49df743b5be6810fac47e01d65ed2f1b708396511d4b','funding_announcement','Lakeshore County Schools board approves digital learning budget','https://lakeshore.example/board/minutes-2026-11','2026-11-18','synthetic','processed',NULL,'claude-sonnet-5-5',1658,403,0.007346,3276,'2026-12-04T08:15:26+00:00');
INSERT INTO "documents" VALUES('N8N-DEMO-001','3d787ba581506d685fc173bc319c5dca9ee6f0bb27d0adaa890ec86de4154572','rfp','RFP 27-208: K-8 Math Intervention Program','https://cedarfalls.example/bids/27-208','2026-12-02','synthetic','processed',NULL,NULL,NULL,NULL,NULL,NULL,'2026-12-04T16:39:23+00:00');
CREATE TABLE runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_type    TEXT NOT NULL,                      -- ingest_districts | match_hubspot | process_signals
    status      TEXT NOT NULL,                      -- running | succeeded | failed
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    stats       TEXT,                               -- JSON
    error       TEXT
);
INSERT INTO "runs" VALUES(1,'ingest_districts','succeeded','2026-12-04T08:15:11+00:00','2026-12-04T08:15:11+00:00','{"run_id": 1, "received": 7, "stored": 5, "duplicates": 2, "invalid": 0}',NULL);
INSERT INTO "runs" VALUES(2,'match_hubspot','succeeded','2026-12-04T08:15:11+00:00','2026-12-04T08:15:11+00:00','{"run_id": 2, "hubspot_companies": 3, "matched": 3, "unmatched": 2}',NULL);
INSERT INTO "runs" VALUES(3,'process_signals','succeeded','2026-12-04T08:15:11+00:00','2026-12-04T08:15:26+00:00','{"run_id": 3, "processed": 5, "skipped": 0, "dup_content": 0, "created": 5, "dup_signals": 1, "unmatched": 0, "failed": 0, "budget_usd": 0.5, "cost_usd": 0.030092, "input_tokens": 8331, "output_tokens": 1343}',NULL);
INSERT INTO "runs" VALUES(4,'rescore_signals','succeeded','2026-12-04T08:16:18+00:00','2026-12-04T08:16:18+00:00','{"run_id": 4, "changed": 1}',NULL);
INSERT INTO "runs" VALUES(5,'crm_plan','succeeded','2026-12-04T08:36:06+00:00','2026-12-04T08:36:07+00:00','{"run_id": 5, "signals_considered": 5, "routes": {"account_owner": 2, "new_account": 1, "watchlist": 1, "ignore": 1}, "actions_created": 9, "actions_already_planned": 0}',NULL);
INSERT INTO "runs" VALUES(6,'crm_execute','succeeded','2026-12-04T08:36:18+00:00','2026-12-04T08:36:18+00:00','{"run_id": 6, "succeeded": 0, "failed": 0, "waiting": 0, "reconciled": 0, "needs_reconciliation": 0}',NULL);
INSERT INTO "runs" VALUES(7,'crm_execute','succeeded','2026-12-04T08:36:25+00:00','2026-12-04T08:36:25+00:00','{"run_id": 7, "succeeded": 0, "failed": 2, "waiting": 2, "reconciled": 0, "needs_reconciliation": 0}',NULL);
INSERT INTO "runs" VALUES(8,'crm_execute','succeeded','2026-12-04T15:44:39+00:00','2026-12-04T15:44:42+00:00','{"run_id": 8, "succeeded": 4, "failed": 0, "waiting": 0, "reconciled": 0, "needs_reconciliation": 0}',NULL);
INSERT INTO "runs" VALUES(9,'crm_plan','succeeded','2026-12-04T15:44:52+00:00','2026-12-04T15:44:53+00:00','{"run_id": 9, "signals_considered": 5, "routes": {"account_owner": 2, "unowned_account": 2, "ignore": 1}, "actions_created": 3, "actions_already_planned": 9}',NULL);
INSERT INTO "runs" VALUES(10,'crm_execute','succeeded','2026-12-04T15:44:53+00:00','2026-12-04T15:44:53+00:00','{"run_id": 10, "succeeded": 0, "failed": 0, "waiting": 0, "reconciled": 0, "needs_reconciliation": 0}',NULL);
CREATE TABLE signal_scores (
    signal_id      INTEGER PRIMARY KEY REFERENCES signals(id),
    relevance      INTEGER NOT NULL,
    urgency        INTEGER NOT NULL,
    opportunity_fit INTEGER NOT NULL,
    total          INTEGER NOT NULL,
    tier           TEXT NOT NULL,
    explanation    TEXT NOT NULL,                   -- JSON array of strings
    scored_at      TEXT NOT NULL
);
INSERT INTO "signal_scores" VALUES(1,40,22,27,89,'hot','["Relevance 40/40: core product fit (assessment, literacy_curriculum).", "Urgency 22/30: deadline 2027-01-15 is 42 days away (\u226490).", "Fit +15: stated value $1,200,000.", "Fit +7: enrollment 18,400.", "Fit +5: district is an existing HubSpot account.", "Total 89/100 \u2192 hot."]','2026-12-04T08:16:18+00:00');
INSERT INTO "signal_scores" VALUES(2,40,8,22,70,'hot','["Relevance 40/40: core product fit (intervention).", "Urgency 8/30: deadline 2027-06-30 is 208 days away.", "Fit +10: stated value $850,000.", "Fit +7: enrollment 9,200.", "Fit +5: district is an existing HubSpot account.", "Total 70/100 \u2192 hot."]','2026-12-04T08:16:18+00:00');
INSERT INTO "signal_scores" VALUES(3,5,30,30,65,'cold','["Relevance 5/40: outside our offering (food_services).", "Urgency 30/30: deadline 2026-12-30 is 26 days away (\u226430).", "Fit +15: stated value $4,500,000.", "Fit +10: enrollment 31,500.", "Fit +5: district is an existing HubSpot account.", "Total 65/100, but capped at cold: outside our offering."]','2026-12-04T08:16:18+00:00');
INSERT INTO "signal_scores" VALUES(5,40,6,25,71,'hot','["Relevance 40/40: core product fit (assessment).", "Urgency 6/30: no dated deadline stated.", "Fit +15: stated value $2,300,000.", "Fit +10: enrollment 22,800.", "Fit +0: district is not yet in HubSpot.", "Total 71/100 \u2192 hot."]','2026-12-04T08:16:18+00:00');
INSERT INTO "signal_scores" VALUES(6,40,6,13,59,'warm','["Relevance 40/40: core product fit (assessment, literacy_curriculum).", "Urgency 6/30: no dated deadline stated.", "Fit +3: contract value not stated.", "Fit +10: enrollment 22,800.", "Fit +0: district is not yet in HubSpot.", "Total 59/100 \u2192 warm."]','2026-12-04T08:16:18+00:00');
INSERT INTO "signal_scores" VALUES(7,40,22,14,76,'hot','["Relevance 40/40: core product fit (assessment, intervention, math_curriculum).", "Urgency 22/30: deadline 2027-01-29 is 56 days away (\u226490).", "Fit +10: stated value $300,000.", "Fit +4: enrollment 4,100.", "Fit +0: district is not yet in HubSpot.", "Total 76/100 \u2192 hot."]','2026-12-04T16:39:23+00:00');
CREATE TABLE signals (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint          TEXT NOT NULL,
    document_id          TEXT NOT NULL REFERENCES documents(id),
    district_id          TEXT REFERENCES districts(id),
    district_match_method TEXT,
    signal_type          TEXT NOT NULL,
    summary              TEXT NOT NULL,
    reference_id         TEXT,
    product_categories   TEXT NOT NULL,             -- JSON array
    estimated_value_usd  INTEGER,
    deadline             TEXT,
    funding_source       TEXT,
    evidence             TEXT NOT NULL,
    extracted_json       TEXT NOT NULL,             -- raw structured output from Claude
    is_duplicate         INTEGER NOT NULL DEFAULT 0,
    duplicate_of         INTEGER REFERENCES signals(id),
    created_at           TEXT NOT NULL
);
INSERT INTO "signals" VALUES(1,'1a4b3b5987633298608d96fa8ce74506','SYN-DOC-001','SYN-AZ-0001','name_state','rfp','The district is soliciting proposals for a K-5 literacy curriculum with an integrated formative assessment platform, teacher professional development, and a principal data dashboard.','RFP 2027-014','["literacy_curriculum", "assessment", "professional_development", "edtech_platform"]',1200000,'2027-01-15',NULL,'Proposals are due January 15, 2027 at 2:00 PM local time.','{"signal_type":"rfp","district_name":"Westbrook Unified School District","district_state":"Arizona","summary":"The district is soliciting proposals for a K-5 literacy curriculum with an integrated formative assessment platform, teacher professional development, and a principal data dashboard.","reference_id":"RFP 2027-014","product_categories":["literacy_curriculum","assessment","professional_development","edtech_platform"],"estimated_value_usd":1200000,"deadline":"2027-01-15","funding_source":null,"evidence":"Proposals are due January 15, 2027 at 2:00 PM local time."}',0,NULL,'2026-12-04T08:15:15+00:00');
INSERT INTO "signals" VALUES(2,'631319c70ccc395a7a9771d1ce6a4ffe','SYN-DOC-002','SYN-CO-0002','name_state','grant_award','The district was awarded an $850,000 state Math Acceleration Grant to fund adaptive math intervention software, tutoring, and teacher coaching in its middle schools.',NULL,'["intervention", "edtech_platform", "professional_development"]',850000,'2027-06-30','Colorado Department of Education Math Acceleration Grant','Funds must be obligated by June 30, 2027 and will support adaptive math intervention software, tutoring, and teacher coaching across the district''s middle schools.','{"signal_type":"grant_award","district_name":"Summit Valley Public Schools","district_state":"Colorado","summary":"The district was awarded an $850,000 state Math Acceleration Grant to fund adaptive math intervention software, tutoring, and teacher coaching in its middle schools.","reference_id":null,"product_categories":["intervention","edtech_platform","professional_development"],"estimated_value_usd":850000,"deadline":"2027-06-30","funding_source":"Colorado Department of Education Math Acceleration Grant","evidence":"Funds must be obligated by June 30, 2027 and will support adaptive math intervention software, tutoring, and teacher coaching across the district''s middle schools."}',0,NULL,'2026-12-04T08:15:17+00:00');
INSERT INTO "signals" VALUES(3,'9f153478a8ee5859d2ce90b3d8133068','SYN-DOC-003','SYN-TX-0003','name_state','rfp','The district seeks proposals for the supply and delivery of frozen and dry goods to its Student Nutrition Services department serving 42 campuses.','RFP 27-031','["food_services"]',4500000,'2026-12-30',NULL,'requests proposals under RFP 27-031 for the supply and delivery of frozen and dry goods to the Student Nutrition Services department for 42 campuses','{"signal_type":"rfp","district_name":"Oakridge Independent School District","district_state":"Texas","summary":"The district seeks proposals for the supply and delivery of frozen and dry goods to its Student Nutrition Services department serving 42 campuses.","reference_id":"RFP 27-031","product_categories":["food_services"],"estimated_value_usd":4500000,"deadline":"2026-12-30","funding_source":null,"evidence":"requests proposals under RFP 27-031 for the supply and delivery of frozen and dry goods to the Student Nutrition Services department for 42 campuses"}',0,NULL,'2026-12-04T08:15:20+00:00');
INSERT INTO "signals" VALUES(4,'1a4b3b5987633298608d96fa8ce74506','SYN-DOC-004','SYN-AZ-0001','name_state','rfp','The district seeks proposals for a K-5 literacy curriculum and formative assessment platform aligned to the science of reading, with professional development and principal dashboards.','2027-014','["literacy_curriculum", "assessment", "professional_development", "edtech_platform"]',1200000,'2027-01-15',NULL,'K-5 literacy curriculum and formative assessment platform aligned to the science of reading, with professional development and principal dashboards. Estimated value $1.2 million over three years. Proposals due January 15, 2027.','{"signal_type":"rfp","district_name":"Westbrook Unified School District","district_state":"AZ","summary":"The district seeks proposals for a K-5 literacy curriculum and formative assessment platform aligned to the science of reading, with professional development and principal dashboards.","reference_id":"2027-014","product_categories":["literacy_curriculum","assessment","professional_development","edtech_platform"],"estimated_value_usd":1200000,"deadline":"2027-01-15","funding_source":null,"evidence":"K-5 literacy curriculum and formative assessment platform aligned to the science of reading, with professional development and principal dashboards. Estimated value $1.2 million over three years. Proposals due January 15, 2027."}',1,1,'2026-12-04T08:15:22+00:00');
INSERT INTO "signals" VALUES(5,'2b06b941aa41237d1f9f0070f6a829ad','SYN-DOC-005','SYN-GA-0005','name_state','budget_allocation','The district approved $2.3 million from its FY2027 budget for digital learning, covering a K-12 reading assessment and progress monitoring system, a Chromebook refresh, and instructional technology coaching.',NULL,'["assessment", "devices_hardware", "professional_development"]',2300000,NULL,'FY2027 budget','approved $2.3 million from its FY2027 budget for digital learning','{"signal_type":"budget_allocation","district_name":"Lakeshore County Schools","district_state":"Georgia","summary":"The district approved $2.3 million from its FY2027 budget for digital learning, covering a K-12 reading assessment and progress monitoring system, a Chromebook refresh, and instructional technology coaching.","reference_id":null,"product_categories":["assessment","devices_hardware","professional_development"],"estimated_value_usd":2300000,"deadline":null,"funding_source":"FY2027 budget","evidence":"approved $2.3 million from its FY2027 budget for digital learning"}',0,NULL,'2026-12-04T08:15:26+00:00');
INSERT INTO "signals" VALUES(6,'3ebc39d04acb6e158ba1e34fc540eb3d','SYN-DOC-005','SYN-GA-0005','name_state','planned_procurement','The technology department plans to issue an RFP for a K-12 reading assessment and progress monitoring system in the first quarter of 2027.',NULL,'["assessment", "literacy_curriculum"]',NULL,NULL,'FY2027 budget','The technology department will issue an RFP for the assessment system in the first quarter of 2027.','{"signal_type":"planned_procurement","district_name":"Lakeshore County Schools","district_state":"Georgia","summary":"The technology department plans to issue an RFP for a K-12 reading assessment and progress monitoring system in the first quarter of 2027.","reference_id":null,"product_categories":["assessment","literacy_curriculum"],"estimated_value_usd":null,"deadline":null,"funding_source":"FY2027 budget","evidence":"The technology department will issue an RFP for the assessment system in the first quarter of 2027."}',0,NULL,'2026-12-04T08:15:26+00:00');
INSERT INTO "signals" VALUES(7,'9adf0e232b2c94979a85626329a3f51e','N8N-DEMO-001','SYN-OR-0004','name_state','rfp','The district is requesting proposals for a K-8 math intervention program with progress monitoring.','RFP 27-208','["math_curriculum", "intervention", "assessment"]',300000,'2027-01-29',NULL,'Proposals for the K-8 math intervention program are due January 29, 2027.','{"signal_type":"rfp","district_name":"Cedar Falls School District","district_state":"Oregon","summary":"The district is requesting proposals for a K-8 math intervention program with progress monitoring.","reference_id":"RFP 27-208","product_categories":["math_curriculum","intervention","assessment"],"estimated_value_usd":300000,"deadline":"2027-01-29","funding_source":null,"evidence":"Proposals for the K-8 math intervention program are due January 29, 2027."}',0,NULL,'2026-12-04T16:39:23+00:00');
CREATE TABLE webhook_events (
    event_id    TEXT PRIMARY KEY,                     -- sender's ID: replays return the original result
    source      TEXT NOT NULL,
    received_at TEXT NOT NULL,
    result      TEXT NOT NULL                         -- JSON
);
INSERT INTO "webhook_events" VALUES('n8n-demo-cedar-falls-0001','n8n','2026-12-04T16:39:23+00:00','{"document_id": "N8N-DEMO-001", "status": "processed", "signal_ids": [7], "signals_created": 1, "signals_duplicate": 0, "signals_unmatched_district": 0}');
CREATE UNIQUE INDEX ux_districts_domain ON districts(domain) WHERE domain IS NOT NULL;
CREATE INDEX ix_districts_name_state ON districts(normalized_name, state);
CREATE INDEX ix_documents_hash ON documents(content_hash);
CREATE INDEX ix_signals_fingerprint ON signals(fingerprint);
CREATE INDEX ix_signals_district ON signals(district_id);
CREATE INDEX ix_crm_actions_status ON crm_actions(status);
CREATE INDEX ix_api_calls_created ON api_calls(created_at);
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('runs',10);
INSERT INTO "sqlite_sequence" VALUES('signals',7);
INSERT INTO "sqlite_sequence" VALUES('crm_actions',21);
INSERT INTO "sqlite_sequence" VALUES('api_calls',9);
COMMIT;
