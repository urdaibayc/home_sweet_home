-- Cloudflare Logpush HTTP requests → BigQuery
-- Native BigQuery destination, partitioned by day and clustered for cheap queries.
--
-- WAF score columns require a Cloudflare plan with WAF Attack Score enabled.
-- If the zone is on Free/Pro, omit those four fields from the Logpush job and
-- either keep the nullable columns or remove them from this table.
--
-- require_partition_filter is a cost guard: every query must filter on
-- EdgeStartTimestamp. Remove it if you need unrestricted ad-hoc queries.

CREATE SCHEMA IF NOT EXISTS `cf_datalake`
OPTIONS (
  location = 'US'
);

CREATE TABLE IF NOT EXISTS `cf_datalake.http_requests` (
  -- Core Request & Timing
  RayID STRING OPTIONS (description = 'Unique Cloudflare request identifier'),
  EdgeStartTimestamp TIMESTAMP OPTIONS (description = 'Timestamp when the edge received the request'),
  EdgeEndTimestamp TIMESTAMP OPTIONS (description = 'Timestamp when the edge finished sending the response'),
  EdgeTimeToFirstByteMs INT64 OPTIONS (description = 'Time to first byte in milliseconds'),
  EdgeColoCode STRING OPTIONS (description = 'IATA airport code of the Cloudflare data center'),

  -- Client Metadata
  ClientIP STRING OPTIONS (description = 'Client IPv4 or IPv6 address; sensitive, restrict access'),
  ClientCountry STRING OPTIONS (description = '2-letter ISO country code'),
  ClientASN INT64 OPTIONS (description = 'Client Autonomous System Number'),
  ClientDeviceType STRING OPTIONS (description = 'Device category (desktop, mobile, tablet, bot)'),
  ClientRequestHost STRING OPTIONS (description = 'Requested hostname'),
  ClientRequestMethod STRING OPTIONS (description = 'HTTP method (GET, POST, etc.)'),
  ClientRequestURI STRING OPTIONS (description = 'Request path and query string; may contain sensitive tokens'),
  ClientRequestProtocol STRING OPTIONS (description = 'HTTP protocol version (HTTP/2, HTTP/3)'),
  ClientRequestReferer STRING OPTIONS (description = 'HTTP Referer header'),
  ClientRequestUserAgent STRING OPTIONS (description = 'HTTP User-Agent header'),

  -- Edge & Origin Response
  EdgeResponseStatus INT64 OPTIONS (description = 'HTTP status code returned to client'),
  EdgeResponseBytes INT64 OPTIONS (description = 'Total bytes sent to client'),
  EdgeResponseContentType STRING OPTIONS (description = 'Response MIME type'),
  OriginResponseStatus INT64 OPTIONS (description = 'HTTP status code returned by origin'),
  OriginResponseDurationMs INT64 OPTIONS (description = 'Upstream origin response time in milliseconds'),

  -- Caching
  CacheCacheStatus STRING OPTIONS (description = 'Cache status (hit, miss, expired, dynamic, bypass)'),
  CacheResponseBytes INT64 OPTIONS (description = 'Bytes served from Cloudflare cache'),

  -- Security & WAF
  WAFAttackScore INT64 OPTIONS (description = 'Overall WAF attack score (1 = likely attack, 99 = clean)'),
  WAFSQLiAttackScore INT64 OPTIONS (description = 'WAF SQL injection score'),
  WAFXSSAttackScore INT64 OPTIONS (description = 'WAF Cross-Site Scripting score'),
  WAFRCEAttackScore INT64 OPTIONS (description = 'WAF Remote Code Execution score'),
  FirewallMatchesActions ARRAY<STRING> OPTIONS (description = 'Actions taken by matched firewall/WAF rules'),
  FirewallMatchesRuleIDs ARRAY<STRING> OPTIONS (description = 'Rule IDs of matched firewall/WAF rules'),
  SecurityLevel STRING OPTIONS (description = 'Zone security level applied to the request')
)
PARTITION BY DATE(EdgeStartTimestamp)
CLUSTER BY ClientRequestHost, EdgeResponseStatus, CacheCacheStatus
OPTIONS (
  description = 'Cloudflare HTTP request logs ingested via Logpush',
  partition_expiration_days = 90,
  require_partition_filter = TRUE
);

-- Logpush retries can duplicate rows. Use this view for deduplicated analysis.
CREATE OR REPLACE VIEW `cf_datalake.http_requests_deduped` AS
SELECT * EXCEPT (rn)
FROM (
  SELECT
    *,
    ROW_NUMBER() OVER (
      PARTITION BY RayID
      ORDER BY EdgeStartTimestamp
    ) AS rn
  FROM `cf_datalake.http_requests`
)
WHERE rn = 1;

-- Safe view for sharing with clients and dashboards: no raw client IP,
-- referer, user-agent, or query string. Keep full URI only in the raw table.
CREATE OR REPLACE VIEW `cf_datalake.http_requests_safe` AS
SELECT
  * EXCEPT (ClientIP, ClientRequestReferer, ClientRequestUserAgent, ClientRequestURI),
  REGEXP_EXTRACT(ClientRequestURI, r'^[^?]*') AS ClientRequestPath
FROM `cf_datalake.http_requests`;
