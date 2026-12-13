-- Run with psql in autocommit mode. Concurrent builds allow student updates.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_students_school_session_class_section
    ON students (school_id, session_id, class_id, section_id);

-- SQLAlchemy emits ILIKE for icontains and LIKE for mobile_number.contains.
-- Each column can be searched independently, including individual name parts.
CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_students_search_trgm
    ON students USING gin (
        admission_number gin_trgm_ops,
        mobile_number gin_trgm_ops,
        first_name gin_trgm_ops,
        middle_name gin_trgm_ops,
        last_name gin_trgm_ops
    );
