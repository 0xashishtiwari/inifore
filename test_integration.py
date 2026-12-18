import sys
import os
sys.path.insert(0, r'C:\Projects\inifore\backend')

# Test imports
try:
    from app.scanner.integration_intelligence import enrich_integration_findings, build_integration_records
    print("integration_intelligence import OK")
except Exception as e:
    print(f"integration_intelligence import error: {e}")
    import traceback
    traceback.print_exc()

try:
    from app.scanner.evidence import EvidenceRecord, EvidenceBatch
    print("evidence import OK")
except Exception as e:
    print(f"evidence import error: {e}")

try:
    from app.scanner.ai_integration_agent import AIIntegrationAgent
    print("ai_integration_agent import OK")
except Exception as e:
    print(f"ai_integration_agent import error: {e}")
