-- FindIt AI initial schema (SRS section 8)
-- Generated from app/models.py; applied via: flask --app run db-upgrade

CREATE TABLE categories (
	id INTEGER NOT NULL, 
	name VARCHAR(100) NOT NULL, 
	is_active BOOLEAN NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (name)
);

CREATE TABLE locations (
	id INTEGER NOT NULL, 
	name VARCHAR(100) NOT NULL, 
	is_active BOOLEAN NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (name)
);

CREATE TABLE users (
	id INTEGER NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	email VARCHAR(255) NOT NULL, 
	student_id VARCHAR(50), 
	department VARCHAR(120), 
	password_hash VARCHAR(255) NOT NULL, 
	role VARCHAR(20) NOT NULL, 
	is_active BOOLEAN NOT NULL, 
	failed_logins INTEGER NOT NULL, 
	locked_until DATETIME, 
	reset_token_hash VARCHAR(64), 
	reset_token_expires DATETIME, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_users_role CHECK (role IN ('student', 'admin')), 
	UNIQUE (student_id)
);
CREATE UNIQUE INDEX ix_users_email ON users (email);

CREATE TABLE audit_logs (
	id INTEGER NOT NULL, 
	admin_id INTEGER, 
	action VARCHAR(100) NOT NULL, 
	target_type VARCHAR(50) NOT NULL, 
	target_id INTEGER, 
	details TEXT, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(admin_id) REFERENCES users (id) ON DELETE SET NULL
);

CREATE TABLE notifications (
	id INTEGER NOT NULL, 
	user_id INTEGER NOT NULL, 
	event_type VARCHAR(40) NOT NULL, 
	title VARCHAR(160) NOT NULL, 
	message TEXT NOT NULL, 
	link VARCHAR(255), 
	is_read BOOLEAN NOT NULL, 
	email_status VARCHAR(20), 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TABLE reports (
	id INTEGER NOT NULL, 
	reference VARCHAR(32) NOT NULL, 
	user_id INTEGER NOT NULL, 
	type VARCHAR(10) NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	title VARCHAR(160) NOT NULL, 
	description TEXT NOT NULL, 
	category_id INTEGER NOT NULL, 
	location_id INTEGER NOT NULL, 
	event_date DATE NOT NULL, 
	holding_place VARCHAR(200), 
	private_details TEXT, 
	photo_hidden BOOLEAN NOT NULL, 
	is_withdrawn BOOLEAN NOT NULL, 
	withdrawal_reason TEXT, 
	expires_at DATETIME NOT NULL, 
	archived_at DATETIME, 
	ai_status VARCHAR(20) NOT NULL, 
	ai_error TEXT, 
	ai_attempts INTEGER NOT NULL, 
	duplicate_of_id INTEGER, 
	expiry_reminded_at DATETIME, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_reports_type CHECK (type IN ('lost', 'found')), 
	CONSTRAINT ck_reports_status CHECK (status IN ('Lost', 'Found', 'Matched', 'Claim Pending', 'Verified', 'Returned', 'Closed')), 
	CONSTRAINT ck_reports_ai_status CHECK (ai_status IN ('pending', 'ready', 'failed')), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE RESTRICT, 
	FOREIGN KEY(category_id) REFERENCES categories (id) ON DELETE RESTRICT, 
	FOREIGN KEY(location_id) REFERENCES locations (id) ON DELETE RESTRICT, 
	FOREIGN KEY(duplicate_of_id) REFERENCES reports (id) ON DELETE SET NULL
);
CREATE UNIQUE INDEX ix_reports_reference ON reports (reference);

CREATE TABLE claims (
	id INTEGER NOT NULL, 
	reference VARCHAR(32) NOT NULL, 
	found_report_id INTEGER NOT NULL, 
	claimant_id INTEGER NOT NULL, 
	lost_report_id INTEGER, 
	status VARCHAR(20) NOT NULL, 
	declaration BOOLEAN NOT NULL, 
	decision_reason TEXT, 
	reviewed_by INTEGER, 
	reviewed_at DATETIME, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_claims_status CHECK (status IN ('Pending', 'Info Requested', 'Approved', 'Rejected', 'Withdrawn', 'Closed')), 
	FOREIGN KEY(found_report_id) REFERENCES reports (id) ON DELETE RESTRICT, 
	FOREIGN KEY(claimant_id) REFERENCES users (id) ON DELETE RESTRICT, 
	FOREIGN KEY(lost_report_id) REFERENCES reports (id) ON DELETE SET NULL, 
	FOREIGN KEY(reviewed_by) REFERENCES users (id) ON DELETE SET NULL
);
CREATE UNIQUE INDEX uq_one_approved_claim_per_found ON claims (found_report_id) WHERE status = 'Approved';
CREATE UNIQUE INDEX ix_claims_reference ON claims (reference);

CREATE TABLE embeddings (
	id INTEGER NOT NULL, 
	report_id INTEGER NOT NULL, 
	kind VARCHAR(10) NOT NULL, 
	model_version VARCHAR(120) NOT NULL, 
	vector BLOB NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_embedding_model UNIQUE (report_id, kind, model_version), 
	CONSTRAINT ck_embedding_kind CHECK (kind IN ('image', 'text')), 
	FOREIGN KEY(report_id) REFERENCES reports (id) ON DELETE CASCADE
);

CREATE TABLE matches (
	id INTEGER NOT NULL, 
	lost_report_id INTEGER NOT NULL, 
	found_report_id INTEGER NOT NULL, 
	score FLOAT NOT NULL, 
	image_score FLOAT, 
	text_score FLOAT NOT NULL, 
	category_score FLOAT NOT NULL, 
	location_score FLOAT NOT NULL, 
	model_version VARCHAR(120) NOT NULL, 
	is_dismissed BOOLEAN NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_match_pair UNIQUE (lost_report_id, found_report_id), 
	CONSTRAINT ck_match_score CHECK (score >= 0 AND score <= 1), 
	FOREIGN KEY(lost_report_id) REFERENCES reports (id) ON DELETE CASCADE, 
	FOREIGN KEY(found_report_id) REFERENCES reports (id) ON DELETE CASCADE
);

CREATE TABLE report_images (
	id INTEGER NOT NULL, 
	report_id INTEGER NOT NULL, 
	file_path VARCHAR(255) NOT NULL, 
	original_name VARCHAR(255) NOT NULL, 
	mime_type VARCHAR(80) NOT NULL, 
	is_public BOOLEAN NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(report_id) REFERENCES reports (id) ON DELETE CASCADE
);

CREATE TABLE reward_points (
	id INTEGER NOT NULL, 
	user_id INTEGER NOT NULL, 
	report_id INTEGER NOT NULL, 
	points INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
	UNIQUE (report_id), 
	FOREIGN KEY(report_id) REFERENCES reports (id) ON DELETE CASCADE
);

CREATE TABLE status_history (
	id INTEGER NOT NULL, 
	report_id INTEGER NOT NULL, 
	old_status VARCHAR(20), 
	new_status VARCHAR(20) NOT NULL, 
	actor_id INTEGER, 
	reason TEXT, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(report_id) REFERENCES reports (id) ON DELETE CASCADE, 
	FOREIGN KEY(actor_id) REFERENCES users (id) ON DELETE SET NULL
);

CREATE TABLE claim_evidence (
	id INTEGER NOT NULL, 
	claim_id INTEGER NOT NULL, 
	question TEXT NOT NULL, 
	answer TEXT NOT NULL, 
	file_path VARCHAR(255), 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(claim_id) REFERENCES claims (id) ON DELETE CASCADE
);

CREATE TABLE handovers (
	id INTEGER NOT NULL, 
	claim_id INTEGER NOT NULL, 
	token_hash VARCHAR(64) NOT NULL, 
	nonce VARCHAR(64) NOT NULL, 
	expires_at DATETIME NOT NULL, 
	issued_by INTEGER, 
	used_at DATETIME, 
	confirmed_by INTEGER, 
	reissue_reason TEXT, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (claim_id), 
	FOREIGN KEY(claim_id) REFERENCES claims (id) ON DELETE CASCADE, 
	FOREIGN KEY(issued_by) REFERENCES users (id) ON DELETE SET NULL, 
	FOREIGN KEY(confirmed_by) REFERENCES users (id) ON DELETE SET NULL
);
CREATE UNIQUE INDEX ix_handovers_token_hash ON handovers (token_hash);

CREATE TABLE match_dismissals (
	id INTEGER NOT NULL, 
	match_id INTEGER NOT NULL, 
	user_id INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_match_dismissal UNIQUE (match_id, user_id), 
	FOREIGN KEY(match_id) REFERENCES matches (id) ON DELETE CASCADE, 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TRIGGER trg_audit_no_update BEFORE UPDATE ON audit_logs
BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;

CREATE TRIGGER trg_audit_no_delete BEFORE DELETE ON audit_logs
BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;
