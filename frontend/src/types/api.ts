/**
 * TypeScript types mirroring the FastAPI schemas in backend/app/schemas/.
 * Only endpoints that actually exist in the backend are typed here.
 */

// --- Auth (app/schemas/auth.py) -------------------------------------------

export interface UserResponse {
  id: string;
  email: string;
  created_at: string;
  updated_at: string;
}

export interface RegisterRequest {
  email: string;
  /** Backend constraint: 8-128 characters. */
  password: string;
}

export interface LoginRequest {
  email: string;
  password: string;
}

/** Backend `TokenResponse` for POST /api/v1/auth/login. */
export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
}

/**
 * What the browser-facing BFF login route returns: the backend token is
 * exchanged for an HttpOnly cookie server-side and is never sent to the
 * client, so only these fields cross the wire.
 */
export interface LoginResponse {
  token_type: string;
  expires_in: number;
}

// --- GitHub (app/schemas/github.py) ---------------------------------------

export interface GitHubInstallInitiateResponse {
  install_url: string;
  state: string;
  state_expires_at: string;
}

/** Response of GET /api/v1/github/callback (backend setup-URL target). */
export interface GitHubInstallationResponse {
  status: string;
  id: string;
  installation_id: number;
  account_login: string;
  account_type: string | null;
}

export interface GitHubRepositoryResponse {
  id: string;
  github_installation_id: string;
  github_repo_id: number;
  name: string;
  full_name: string;
  description: string | null;
  is_private: boolean;
  default_branch: string | null;
  html_url: string | null;
  owner_login: string | null;
  github_updated_at: string | null;
  is_accessible: boolean;
}

export interface GitHubRepositoryListResponse {
  items: GitHubRepositoryResponse[];
  total: number;
  page: number;
  per_page: number;
  total_pages: number;
}

// --- Repository imports (app/schemas/repository_imports.py) ----------------

export type RepositoryImportStatus =
  | "PENDING"
  | "PROCESSING"
  | "COMPLETED"
  | "FAILED";

/** POST /github/repositories/{id}/imports request body. */
export interface StartRepositoryImportRequest {
  /** Omit (or null) to import the repository's default branch head. */
  branch?: string | null;
}

/**
 * Import job view. Deliberately excludes server internals: no
 * filesystem paths, workspace identifiers, Celery task ids, or tokens.
 */
export interface RepositoryImportResponse {
  id: string;
  repository_id: string;
  status: RepositoryImportStatus;
  branch: string;
  commit_sha: string;
  file_count: number | null;
  size_bytes: number | null;
  error_message: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

// --- Repository scans (app/schemas/repository_scans.py) -------------------

export type RepositoryScanStatus =
  | "PENDING"
  | "PROCESSING"
  | "COMPLETED"
  | "FAILED";

export type ScanIntegrationType =
  | "direct_http"
  | "sdk"
  | "configuration"
  | "dependency";

export type ScanResolutionStatus =
  | "confirmed"
  | "inferred"
  | "unresolved"
  | "sdk_detected";

/** POST /github/repositories/{id}/scans request body (all optional). */
export interface StartRepositoryScanRequest {
  /** Omit to scan the latest successful import's workspace. */
  import_id?: string | null;
  repository_import_id?: string | null;
}

/**
 * Scan job view. Deliberately excludes server internals: no filesystem
 * paths, workspace identifiers, or Celery task ids.
 */
export interface RepositoryScanResponse {
  id: string;
  scan_id: string | null;
  repository_id: string;
  repository_import_id: string | null;
  import_id: string | null;
  status: RepositoryScanStatus;
  progress: number;
  commit_sha: string | null;
  languages: Record<string, number> | null;
  files_scanned: number;
  files_skipped: number;
  files_failed: number;
  total_findings: number;
  api_integrations: number;
  http_requests: number;
  sdk_dependencies: number;
  unresolved_findings: number;
  duration_seconds: number | null;
  error_message: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

/** Endpoint classification assigned by the backend scanner. */
export type ApiClassification =
  | "THIRD_PARTY_API"
  | "INTERNAL_API"
  | "LOCAL_OR_DEVELOPMENT"
  | "CONFIGURATION_OR_DOCUMENTATION"
  | "UNKNOWN_EXTERNAL";

export type IntegrationCategory =
  | "API_INTEGRATION"
  | "EXTERNAL_SDK"
  | "EXTERNAL_ASSET"
  | "EXTERNAL_LINK"
  | "CONFIGURATION_OR_DOCUMENTATION"
  | "UNKNOWN_EXTERNAL"
  | "INTERNAL_API"
  | "LOCAL_OR_DEVELOPMENT"
  | "FRAMEWORK"
  | "UTILITY_LIBRARY";

export type ImportanceLevel =
  | "CRITICAL"
  | "HIGH"
  | "MEDIUM"
  | "LOW"
  | "INFORMATIONAL"
  | "UNKNOWN";

export interface HostnameCount {
  hostname: string;
  count: number;
}

export interface IntegrationOperationResponse {
  finding_id: string;
  integration_type: ScanIntegrationType | string;
  operation: string;
  http_method: string | null;
  endpoint: string | null;
  source_file: string;
  line_number: number;
  confidence: number;
  evidence: Record<string, unknown>;
}

export type MonitoringEligibility =
  | "READY_TO_MONITOR"
  | "NEEDS_HOST_RESOLUTION"
  | "NEEDS_CONTRACT_DISCOVERY"
  | "NEEDS_USER_REVIEW"
  | "NOT_MONITORABLE"
  | "EXCLUDED";

export interface IntegrationRecordResponse {
  integration_key: string;
  service_name: string;
  hostname: string | null;
  base_url: string | null;
  provider_id: string | null;
  monitoring_eligibility: MonitoringEligibility | string;
  category: IntegrationCategory | string;
  sdk_name: string | null;
  http_client: string | null;
  operations: IntegrationOperationResponse[];
  application_features: string[];
  source_files: string[];
  importance: ImportanceLevel | string;
  confidence: number;
  evidence: Array<Record<string, unknown>>;
  unresolved_items: string[];
}

/** Aggregate summary of one scan (GET …/scans/{scanId}/summary). */
export interface ScanSummaryResponse {
  scan_id: string;
  repository_id: string;
  status: RepositoryScanStatus;
  progress: number;
  languages: Record<string, number>;
  detected_languages: string[];
  supported_languages: string[];
  unsupported_languages: string[];
  files_scanned: number;
  files_skipped: number;
  files_failed: number;
  api_integrations: number;
  api_integrations_discovered: number;
  http_requests: number;
  http_requests_discovered: number;
  sdk_dependencies: number;
  sdks_detected: string[];
  sdk_findings: number;
  sdk_integrations_used: number;
  direct_http_integrations: number;
  external_asset_providers: number;
  external_links: number;
  unknown_external_findings: number;
  unused_sdk_dependencies: number;
  critical_high_integrations: number;
  unique_confirmed_api_integrations: number;
  active_sdk_integrations: number;
  sdk_dependency_only_integrations: number;
  unique_api_operations: number;
  monitorable_integrations: number;
  raw_evidence_records: number;
  excluded_findings: number;
  unresolved_host_findings: number;
  framework_utility_dependencies: number;
  dependency_findings: number;
  classification_counts: Record<string, number>;
  integration_category_counts: Record<string, number>;
  third_party_findings: number;
  integrations: IntegrationRecordResponse[];
  hostnames: HostnameCount[];
  total_findings: number;
  unresolved_findings: number;
  duration_seconds: number | null;
  scan_duration: number | null;
  error_message: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

/** One normalized discovery (source evidence, confidence, resolution). */
export interface ScanFindingResponse {
  id: string;
  finding_id: string;
  scan_id: string;
  repository_id: string;
  integration_type: ScanIntegrationType | string;
  provider_name: string | null;
  provider: string | null;
  language: string;
  framework: string | null;
  url: string | null;
  url_template: string | null;
  original_expression: string | null;
  http_method: string | null;
  http_client_library: string | null;
  sdk_name: string | null;
  sdk_package: string | null;
  dependency_version: string | null;
  source_file: string;
  line_number: number;
  end_line_number: number | null;
  function_name: string | null;
  class_name: string | null;
  detection_method: string;
  resolution_status: ScanResolutionStatus | string;
  api_classification: ApiClassification | string;
  integration_category: IntegrationCategory | null;
  integration_key: string | null;
  usage_level: string | null;
  application_features: string[];
  importance: ImportanceLevel | string;
  hostname: string | null;
  endpoint_path: string | null;
  base_url: string | null;
  classification_reason: string | null;
  status: string | null;
  confidence: number;
  confidence_level: string;
  evidence: Record<string, unknown>;
  created_at: string | null;
  updated_at: string | null;
}

/** Paginated findings envelope (items/findings carry the same rows). */
export interface PaginatedFindingsResponse {
  items: ScanFindingResponse[];
  findings: ScanFindingResponse[];
  total: number;
  limit: number;
  offset: number;
  scan_id: string;
  repository_id: string;
}

/** Paginated scan-history envelope (items/scans carry the same rows). */
export interface PaginatedScansResponse {
  items: RepositoryScanResponse[];
  scans: RepositoryScanResponse[];
  total: number;
  limit: number;
  offset: number;
  repository_id: string;
}

/** Query filters accepted by the findings endpoint. */
export interface ScanFindingFilters {
  language?: string | null;
  provider?: string | null;
  integrationType?: string | null;
  resolutionStatus?: string | null;
  detectionMethod?: string | null;
  httpMethod?: string | null;
  classification?: string | null;
  hostname?: string | null;
  minConfidence?: number | null;
  limit?: number;
  offset?: number;
}

// --- Monitoring agent (app/schemas/monitoring.py) --------------------------

export type AgentVerdict = "MONITOR" | "REVIEW" | "IGNORE";
export type ApprovalStatus = "PENDING_REVIEW" | "APPROVED" | "REJECTED";
export type MonitoringStatus = "NOT_STARTED" | "ACTIVE" | "PAUSED";
export type ChangeSeverity = "BREAKING" | "NON_BREAKING" | "INFO";
export type ChangeEventStatus =
  | "NEW"
  | "ACKNOWLEDGED"
  | "PR_CREATED"
  | "PR_FAILED"
  | "RESOLVED";
export type PullRequestStatus = "PENDING" | "CREATED" | "FAILED" | "SKIPPED";
export type MonitorSourceType =
  | "openapi"
  | "docs"
  | "changelog"
  | "endpoint"
  | "custom";

export interface MonitorSourceResponse {
  id: string;
  monitored_api_id: string;
  source_type: MonitorSourceType | string;
  source_url: string;
  label: string | null;
  origin: string;
  is_active: boolean;
  last_checked_at: string | null;
  last_status: string | null;
  last_error: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface MonitoredApiOperation {
  operation?: string | null;
  http_method?: string | null;
  endpoint?: string | null;
  source_file?: string | null;
  line_number?: number | null;
  [key: string]: unknown;
}

export interface MonitoredAPIResponse {
  id: string;
  repository_id: string;
  repository_full_name: string | null;
  scan_id: string | null;
  integration_key: string;
  service_name: string;
  provider_id: string | null;
  hostname: string | null;
  base_url: string | null;
  category: string;
  sdk_name: string | null;
  http_client: string | null;
  eligibility: MonitoringEligibility | string;
  agent_verdict: AgentVerdict | string;
  agent_reasoning: string;
  agent_confidence: number;
  agent_model: string | null;
  importance: ImportanceLevel | string;
  features: string[];
  operations: MonitoredApiOperation[];
  source_files: string[];
  evidence: Array<Record<string, unknown>>;
  unresolved_items: string[];
  approval_status: ApprovalStatus | string;
  monitoring_status: MonitoringStatus | string;
  approved_snapshot: Record<string, unknown> | null;
  approved_at: string | null;
  last_agent_run_at: string | null;
  last_checked_at: string | null;
  last_change_at: string | null;
  sources: MonitorSourceResponse[];
  created_at: string | null;
  updated_at: string | null;
}

export interface PaginatedMonitoredApisResponse {
  items: MonitoredAPIResponse[];
  total: number;
  limit: number;
  offset: number;
  repository_id: string | null;
}

export interface ApproveResultResponse {
  approved: MonitoredAPIResponse[];
  approved_count: number;
  skipped_count: number;
}

export interface CreateMonitorSourceRequest {
  source_type: MonitorSourceType | string;
  source_url: string;
  label?: string | null;
}

export interface UpdateMonitorSourceRequest {
  source_type?: string | null;
  source_url?: string | null;
  label?: string | null;
  is_active?: boolean | null;
}

export interface ApiChangeDetail {
  kind?: string;
  path?: string | null;
  method?: string | null;
  breaking?: boolean;
  detail?: string;
  [key: string]: unknown;
}

export interface ApiChangeEventResponse {
  id: string;
  monitored_api_id: string;
  monitor_source_id: string | null;
  repository_id: string;
  repository_full_name: string | null;
  service_name: string | null;
  change_type: string;
  severity: ChangeSeverity | string;
  summary: string;
  details: ApiChangeDetail[];
  status: ChangeEventStatus | string;
  created_at: string | null;
  updated_at: string | null;
}

export interface PaginatedChangesResponse {
  items: ApiChangeEventResponse[];
  total: number;
  limit: number;
  offset: number;
  repository_id: string | null;
}

export interface PullRequestResponse {
  id: string;
  repository_id: string;
  repository_full_name: string | null;
  monitored_api_id: string;
  change_event_id: string | null;
  branch_name: string;
  base_branch: string;
  title: string;
  body: string;
  file_path: string;
  pr_url: string | null;
  pr_number: number | null;
  commit_sha: string | null;
  status: PullRequestStatus | string;
  error_message: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface PaginatedPullRequestsResponse {
  items: PullRequestResponse[];
  total: number;
  limit: number;
  offset: number;
  repository_id: string | null;
}

export interface MonitoringSummaryResponse {
  pending_review: number;
  monitoring: number;
  paused: number;
  rejected: number;
  new_changes: number;
  breaking_changes: number;
  pull_requests_created: number;
  pull_requests_failed: number;
  agent_llm_enabled: boolean;
  agent_model: string | null;
}

export interface AgentAnalysisStartedResponse {
  scan_id: string;
  repository_id: string;
  status: string;
}

// --- Health (app/schemas/health.py) ---------------------------------------

export interface HealthResponse {
  status: string;
  service: string;
}

// --- FastAPI errors ---------------------------------------------------------

export interface FastApiValidationItem {
  loc?: Array<string | number>;
  msg?: string;
  type?: string;
}

/** FastAPI error body: `detail` is a string, or a list of items on 422. */
export interface FastApiErrorBody {
  detail?: string | FastApiValidationItem[];
}
