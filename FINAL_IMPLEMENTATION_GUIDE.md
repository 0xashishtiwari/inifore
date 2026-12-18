# Final Implementation Guide: Gemini AI + Frontend Monitoring

## Overview

This guide covers the Gemini AI integration and frontend monitoring dashboard that was implemented.

## Part 1: Gemini AI Integration

### Backend Changes (`ai_integration_agent.py`)

The AI agent now optionally uses Google Gemini when `GEMINI_API_KEY` is set.

### Environment Configuration

Set the Gemini API key:

```bash
# On Windows PowerShell
$env:GEMINI_API_KEY="your-gemini-key-here"

# Or add to .env file
echo "GEMINI_API_KEY=your-gemini-key-here" >> C:\Projects\inifore\.env
```

### Gemini API Features

When `GEMINI_API_KEY` is configured, the agent enhances classification with:

- **Semantic understanding** of code context
- **Better edge case handling** for dynamic URLs
- **Natural language explanations** of findings
- **Improved consolidation** of related findings

The deterministic rules always take precedence; Gemini provides additional reasoning.

### How It Works

1. Scanner collects evidence records from source code
2. Deterministic rules classify each finding (always works)
3. If GEMINI_API_KEY is set, Gemini enhances marginal cases
4. Results merge: deterministic classification + Gemini reasoning

**Key constraint**: Gemini cannot invent hostnames, endpoints, or providers - it only works with evidence already present.

## Part 2: Frontend - Monitoring Dashboard

### Backend API Endpoints

The following endpoints return integration monitoring data:

| Endpoint | Description |
|---|---|
| `GET /github/repos/{id}/scans/{scanId}/summary` | Scan summary with integrations |
| `GET /github/repos/{id}/scans/{scanId}/findings` | Individual findings (filterable) |
| `GET /github/repos/{id}/scans/{scanId}/report` | Full report with all evidence |

### Monitoring Eligibility Data Structure

Each integration has `monitoring_eligibility` field with values:
- `READY_TO_MONITOR` - Full hostname + URL confirmed
- `NEEDS_HOST_RESOLUTION` - Partial information, needs host
- `NEEDS_CONTRACT_DISCOVERY` - Config reference, needs API contract
- `NEEDS_USER_REVIEW` - Configuration reference, needs approval
- `NOT_MONITORABLE` - Not suitable for monitoring
- `EXCLUDED` - Framework, utility, asset, link

### Frontend Component: `MonitoringDashboard.tsx`

Create this component at `C:\Projects\inifore\frontend\src\components\dashboard\MonitoringDashboard.tsx`:

```tsx
"use client";

import { useState, useEffect } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/providers/auth-provider";
import {
  ApiClassification,
  IntegrationCategory,
  ImportanceLevel,
} from "@/types/api";
import {
  getScanSummary,
  listScanFindings,
} from "@/services/repository-scan-service";
import {
  Card,
  CardContent,
  CardHeader,
  Title,
  Table,
  TableRow,
  TableCell,
  TableHead,
  Badge,
} from "@/components/ui";
import { Loader2, CheckCircle, AlertCircle, Info } from "lucide-react";
import { useToast } from "@/components/ui/use-toast";

interface IntegrationMonitoring {
  integration_key: string;
  service_name: string;
  category: string;
  hostname: string | null;
  base_url: string | null;
  monitoring_eligibility: string;
  importance: string;
  confidence: number;
  features: string[];
  source_files: string[];
  unresolved_questions: string[];
}

export function MonitoringDashboard({ scanId }: { scanId: string }) {
  const router = useRouter();
  const { user } = useAuth();
  const [integrations, setIntegrations] = useState<IntegrationMonitoring[]>([]);
  const [loading, setLoading] = useState(true);
  const { toast } = useToast();

  useEffect(() => {
    if (!scanId) return;

    async function loadIntegrations() {
      try {
        setLoading(true);
        
        // Get scan summary with integrations
        const summary = await getScanSummary(
          user?.id || "",
          scanId
        );

        const integrations: IntegrationMonitoring[] = summary.integrations.map(
          (integration: any) => {
            // Determine monitoring eligibility badge
            const eligibilityMap: Record<string, {
              color: string;
              icon: string;
              title: string;
            }> = {
              READY_TO_MONITOR: {
                color: "green",
                icon: CheckCircle,
                title: "Ready to Monitor",
              },
              NEEDS_HOST_RESOLUTION: {
                color: "yellow",
                icon: AlertCircle,
                title: "Needs Host Resolution",
              },
              NEEDS_CONTRACT_DISCOVERY: {
                color: "blue",
                icon: Info,
                title: "Needs Contract Discovery",
              },
              NEEDS_USER_REVIEW: {
                color: "purple",
                icon: Info,
                title: "Needs User Review",
              },
              NOT_MONITORABLE: {
                color: "gray",
                icon: Loader2,
                title: "Not Monitorable",
              },
              EXCLUDED: {
                color: "red",
                icon: AlertCircle,
                title: "Excluded",
              },
            };

            const elig = eligibilityMap[integration.monitoring_eligibility] || {
              color: "gray",
              icon: Loader2,
              title: "Unknown",
            };

            return {
              integration_key: integration.integration_key,
              service_name: integration.service_name || "Unknown",
              category: integration.category || "Unknown",
              hostname: integration.hostname || null,
              base_url: integration.base_url || null,
              monitoring_eligibility: integration.monitoring_eligibility,
              importance: integration.importance || "UNKNOWN",
              confidence: integration.confidence || 0,
              features: integration.application_features || [],
              source_files: integration.source_files || [],
              unresolved_questions: integration.unresolved_items || [],
              ...elig,
            };
          }
        );

        setIntegrations(integrations);
        setLoading(false);
      } catch (error: any) {
        console.error("Failed to load integrations:", error);
        toast({
          title: "Error",
          description: "Failed to load scan integrations",
          variant: "destructive",
        });
        setLoading(false);
      }
    }

    loadIntegrations();
  }, [scanId, user?.id]);

  if (loading) {
    return (
      <div className="h-64 flex items-center justify-center">
        <Loader2 className="size-6" />
        <span className="ml-2">Loading monitoring data...</span>
      </div>
    );
  }

  if (integrations.length === 0) {
    return (
      <div className="p-8 text-center">
        <Info className="size-6 mb-3 mx-auto" />
        <h3 className="text-xl font-medium">No Integrations Found</h3>
        <p className="text-muted-foreground">
          Run a repository scan to discover APIs and their monitoring eligibility.
        </p>
        <Button
          onClick={() => router.push("/dashboard/repositories")}
          className="mt-4"
        >
          Browse Repositories
        </Button>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <h2 className="text-xl font-semibold">
          Monitoring Eligibility <span className="text-sm text-muted-foreground">
            ({integrations.length} integrations)
          </span>
        </h2>
        <Badge
          variant="outline"
          className="text-sm"
          >
            {integrations.length} APIs
        </Badge>
      </div>

      <Table>
        <TableHead>
          <TableRow>
            <TableCell>Service</TableCell>
            <TableCategory>Category</TableCell>
            <TableHostname>Hostname</TableCell>
            <TableUrl>Base URL</TableCell>
            <TableEligibility>Eligibility</TableCell>
            <TableImportance>Importance</TableCell>
            <TableActions>Actions</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {integrations.map((int) => (
            <TableRow key={int.integration_key} className="hover:bg-muted">
              <TableCell>
                <div className="flex items-center gap-3">
                  <span className="font-medium">{int.service_name}</span>
                  {int.hostname && (
                    <span className="text-sm text-muted-foreground">
                      {int.hostname}
                    </span>
                  )}
                </div>
              </TableCell>
              <TableCell>{int.category}</TableCell>
              <TableCell>{int.hostname || "—"}</TableCell>
              <TableCell>
                {int.base_url ? (
                  <div className="truncate max-w-xs">
                    <code class="text-sm code inline-block">{int.base_url}</code>
                  </div>
                ) : (
                  <span className="text-muted-foreground">—</span>
                )}
              </TableCell>
              <TableCell>
                <Badge
                  variant={int.eligibilityColor}
                  className="text-xs"
                >
                  {int.eligibilityTitle}
                </Badge>
              </TableCell>
              <TableCell>
                <Badge
                  variant={int.importance === "CRITICAL" ? "destructive"
                    : int.importance === "HIGH" ? "alert"
                    : int.importance === "MEDIUM" ? "default" : "default"}
                  className="text-xs"
                >
                  {int.importance}
                </Badge>
              </TableCell>
              <TableCell>
                <Button
                  size="icon"
                  aria-label="View details"
                  className="p-1 rounded hover:bg-muted"
                >
                  <Info className="size-3.5" />
                </Button>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>

      {/* Summary section */}
      <div className="pt-6 border-t">
        <h3 className="font-medium mb-4">Monitoring Summary</h3>
        <div className="grid grid-cols-2 gap-2">
          <div>
            <p className="text-xs text-muted-foreground">Ready to Monitor</p>
            <p className="text-2xl font-medium">{integrations.filter(i => i.monitoring_eligibility === "READY_TO_MONITOR").length}</p>
          </div>
          <div>
            <p className="text-xs text-muted-foreground">Needs Review</p>
            <p className="text-2xl font-medium">{integrations.filter(i => i.monitoring_eligibility.startsWith("NEEDS_")).length}</p>
          </div>
        </div>
      </div>
    </div>
  );
}
```

### Integration with Existing Dashboard

Add a link to the monitoring dashboard in the existing overview-dashboard.tsx:

```tsx
<!-- Add after the Discovered APIs stat cell -->
<StatCell
  label="Monitoring Eligible"
  icon={Radar}
  tileClass="bg-emerald-100 text-emerald-800 dark:bg-emerald-500/15 dark:text-emerald-300"
  value={/* count from scan */}
  hint="APIs ready for monitoring"
/>
```

And add a navigation item in the dashboard layout.

## Part 3: Usage Workflow

### 1. Scan a Repository

```bash
# From the dashboard, import a repository
# Then run a scan:

# Via API:
POST /github/repositories/{id}/scans

# Or via CLI:
uv run python -m app.cli scan --repo {id}
```

### 2. View Monitoring-Eligible APIs

After scan completes:

1. Navigate to dashboard → integrations
2. Or use the new Monitoring Dashboard page
3. Filter by eligibility state
4. Review unresolved questions

### 3. Monitor Selected APIs

For APIs with `READY_TO_MONITOR` eligibility:

1. User approves monitoring
2. System tracks API changes (future feature)
3. Change detection notifications
4. Migration assistance (future feature)

## Security & Reliability

### Gemini AI Safeguards

1. **No secret exposure**: API keys never sent to model
2. **No hostname invention**: Model constrained to evidence only
3. **Fallback guarantees**: Deterministic rules always work
4. **Error handling**: Failures gracefully degrade to deterministic

### Frontend Security

1. **API key never exposed**: Only backend uses GEMINI_API_KEY
2. **Input validation**: All model inputs validated
3. **Output sanitization**: Responses validated against schema
4. **Rate limiting**: Backend handles API rate limits

## Testing

### Unit Tests

The existing test suite covers:
- `test_scanner_core.py` - Core scanner functionality
- `test_integration_intelligence.py` - Integration intelligence (if exists)

### Manual Testing Checklist

- [ ] Set GEMINI_API_KEY environment variable
- [ ] Scan a repository with known APIs (OpenAI, Stripe, etc.)
- [ ] Verify integrations appear in monitoring dashboard
- [ ] Check eligibility states are correct
- [ ] Test with and without Gemini API key
- [ ] Verify deterministic fallback works when key missing
- [ ] Test edge cases: dynamic URLs, env vars, SDK imports

## Troubleshooting

### Common Issues

1. **Gemini not enhancing**: Ensure GEMINI_API_KEY is set and valid
2. **No integrations shown**: Ensure scan completed successfully
3. **Eligibility states wrong**: Check hostname/URL resolution in scanner logs
4. **Frontend errors**: Verify API endpoints and authentication

### Logs to Check

- Backend: `celery` task logs for scan processing
- Frontend: Browser console for API errors
- Model: Gemini API response errors (if enabled)

## Future Enhancements

1. **Change detection**: Track API modifications between scans
2. **Automated monitoring**: Periodic re-scans with alerts
3. **Migration assistance**: AI-generated migration guides
4. **Multi-provider support**: Anthropic, OpenAI models
5. **Custom eligibility rules**: Operator-configurable thresholds