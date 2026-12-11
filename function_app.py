import json
import logging
from datetime import datetime, timezone

import azure.functions as func

app = func.FunctionApp()

REQUIRED_TABLES = {"dbo.Clients", "dbo.Projects", "dbo.SupportTickets"}

# run function every 5 minutes to validate the migration record counts
@app.function_name(name="MigrationValidation")
@app.timer_trigger(
    schedule="0 */2 * * * *",
    arg_name="timer",
    run_on_startup=False
)

# get all records from the migrated Azure SQL database for the required tables
@app.sql_input(
    arg_name="records",
    command_text="""
        SELECT 'dbo.Clients' AS TableName, COUNT_BIG(*) AS RecordCount
        FROM dbo.Clients

        UNION ALL

        SELECT 'dbo.Projects', COUNT_BIG(*)
        FROM dbo.Projects

        UNION ALL

        SELECT 'dbo.SupportTickets', COUNT_BIG(*)
        FROM dbo.SupportTickets
    """,
    command_type="Text",
    connection_string_setting="SqlConnectionString"
)

# attach blob input and output bindings to the function for reading the baseline and writing the validation report
@app.blob_input(
    arg_name="baseline",
    path="sql-migration/baseline.json",
    connection="MigrationStorage"
)
@app.blob_output(
    arg_name="report",
    path="project-files/reports/validation-{rand-guid}.json",
    connection="MigrationStorage"
)

def migration_validation(
    timer: func.TimerRequest,
    records: func.SqlRowList,
    baseline: func.InputStream,
    report: func.Out[str]
):
    # Read the pre-migration baseline from Blob Storage.
    if baseline is None:
      logging.error(
        "Baseline file could not be retrieved from "
        "sql-migration/baseline.json"
    )
    raise FileNotFoundError(
        "Missing sql-migration/baseline.json"
    )

    expected = json.loads(baseline.read())

    if (
        not isinstance(expected, dict)
        or set(expected) != REQUIRED_TABLES
        or any(type(count) is not int or count < 0
               for count in expected.values())
    ):
        raise ValueError("Invalid migration baseline")

    # Read exact row counts from the migrated Azure SQL database.
    actual = {}

    for row in records:
        data = json.loads(row.to_json())
        actual[data["TableName"]] = data["RecordCount"]

    # Compare expected and actual counts, including missing tables.
    results = []

    for table, expected_count in expected.items():
        actual_count = actual.get(table)
        results.append({
            "table": table,
            "expected": expected_count,
            "actual": actual_count,
            "difference": (
                actual_count - expected_count
                if actual_count is not None else None
            ),
            "status": "PASS" if actual_count == expected_count else "FAIL"
        })

    passed = (
        set(actual) == REQUIRED_TABLES
        and all(result["status"] == "PASS" for result in results)
    )

    validation_report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "status": "PASS" if passed else "FAIL",
        "expected_total": sum(expected.values()),
        "actual_total": sum(actual.values()),
        "results": results
    }

    # Store one report per execution.
    report.set(json.dumps(validation_report, indent=4))

    if passed:
        logging.info("Migration record count validation passed.")
    else:
        logging.warning("Migration discrepancies detected.")
