import azure.functions as func
import json
import logging
from datetime import datetime, timezone

app = func.FunctionApp()



# Run function every 5 minutes to validate the migration record counts
@app.function_name(name="MigrationValidation")
@app.timer_trigger(
    schedule="0 */5 * * * *",
    arg_name="timer",
    run_on_startup=False
)

# Run query in sql db
@app.sql_input(
    arg_name="records",
    command_text="""
        SELECT 'Customers' AS TableName,
               COUNT(*) AS RecordCount
        FROM dbo.Customers

        UNION ALL

        SELECT 'Projects', COUNT(*)
        FROM dbo.Projects

        UNION ALL

        SELECT 'SupportTickets', COUNT(*)
        FROM dbo.SupportTickets
    """,
    command_type="Text",
    connection_string_setting="SqlConnectionString"
)

@app.blob_input(
    arg_name="baseline",
    path="migration/baseline.json",
    connection="MigrationStorage"
)

# add date stamp to report name to avoid overwriting previous reports
@app.blob_output(
    arg_name="report",
    path="migration/reports/validation-{rand-guid}.json",
    connection="MigrationStorage"
)

def migration_validation(
    timer: func.TimerRequest,
    records: func.SqlRowList,
    baseline: func.InputStream,
    report: func.Out[str]
):
    # Retrieve original on-premises record counts
    expected_counts = json.loads(baseline.read())

    required_tables = {
        "Customers",
        "Projects",
        "SupportTickets"
    }

    # Ensure the baseline contains all required tables
    if set(expected_counts) != required_tables:
        raise ValueError("Invalid migration baseline")

    # Retrieve migrated record counts
    actual_counts = {}

    for row in records:
        data = json.loads(row.to_json())

        actual_counts[data["TableName"]] = data["RecordCount"]

    # Compare record counts
    results = []

    for table, expected in expected_counts.items():
        actual = actual_counts.get(table)

        results.append({
            "table": table,
            "expected": expected,
            "actual": actual,
            "status": "PASS" if actual == expected else "FAIL"
        })

    # Determine overall migration validation status
    passed = all(
        result["status"] == "PASS"
        for result in results
    )

    # Generate validation report
    validation_report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "status": "PASS" if passed else "FAIL",
        "results": results
    }

    # Write report to Blob Storage
    report.set(json.dumps(validation_report, indent=4))

    # Record execution results
    if passed:
        logging.info("Migration record count validation passed.")
    else:
        logging.warning("Migration discrepancies detected.")