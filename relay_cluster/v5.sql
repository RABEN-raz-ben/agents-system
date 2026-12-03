CREATE TABLE control_request_limits (
    actor text PRIMARY KEY CHECK (length(actor) BETWEEN 1 AND 100),
    minute timestamptz NOT NULL,
    requests integer NOT NULL CHECK (requests > 0)
);
