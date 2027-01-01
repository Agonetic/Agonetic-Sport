-- vega:online
SET LOCAL lock_timeout = '3s';

-- Interpret the date bounds as UTC, like the partition name and the collector's month cache.
ALTER FUNCTION ops.ensure_fetch_log_partition(timestamptz) SET TimeZone = 'UTC';
