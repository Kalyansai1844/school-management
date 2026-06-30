import json
import logging
import re
import datetime
from typing import List, Any, Dict, Tuple

logger = logging.getLogger(__name__)


def mask_confidential_value(column_name: str, val: Any) -> Any:
    """
    Masks PII columns like phone numbers and emails to protect student/parent privacy.
    """
    if val is None:
        return val
    
    col_lower = column_name.lower()
    val_str = str(val)
    
    if "email" in col_lower:
        if "@" in val_str:
            parts = val_str.split("@")
            username = parts[0]
            domain = parts[1]
            if len(username) > 2:
                masked_user = username[0] + "*" * (len(username) - 2) + username[-1]
            else:
                masked_user = username[0] + "*"
            return f"{masked_user}@{domain}"
            
    elif "phone" in col_lower or "mobile" in col_lower:
        # Keep last 4 digits, mask the rest
        clean_digits = re.sub(r"\D", "", val_str)
        if len(clean_digits) > 4:
            return "*" * (len(clean_digits) - 4) + clean_digits[-4:]
        return "****"
        
    return val


def format_localization_value(column_name: str, val: Any) -> Any:
    """
    Formats raw decimals and dates into reader-friendly localized strings.
    """
    if val is None:
        return val
    
    col_lower = column_name.lower()
    
    # Currency formatting (Tuition fee, Paid, Balance, etc.)
    if any(keyword in col_lower for keyword in ("amount", "paid", "balance", "fee", "collected", "outstanding", "revenue")):
        if isinstance(val, (int, float)):
            return f"${val:,.2f}"  # Enforce USD currency representation
            
    # Date formatting
    if "date" in col_lower or "created_at" in col_lower or "payment_date" in col_lower:
        if isinstance(val, str):
            # If ISO format (e.g. 2026-06-26T12:00:00)
            try:
                dt = datetime.datetime.fromisoformat(val)
                return dt.strftime("%B %d, %Y")
            except Exception:
                pass
                
    return val


class ResponseFormatter:
    @staticmethod
    def format_results_for_llm(
        columns: List[str], 
        rows: List[List[Any]], 
        max_rows: int = 5
    ) -> str:
        """
        Structures columns and raw row values into a compact, token-optimized
        JSON string. Limits records to max_rows to avoid token bloat during summarization.
        """
        if not rows:
            return json.dumps({
                "records": [], 
                "total_record_count": 0, 
                "message": "No records matched the query."
            })

        truncated_rows = rows[:max_rows]
        
        # Build dictionaries matching columns to values (applying masking for LLM privacy too)
        records = []
        for row in truncated_rows:
            masked_record = {}
            for col, val in zip(columns, row):
                masked_record[col] = mask_confidential_value(col, val)
            records.append(masked_record)
            
        payload: Dict[str, Any] = {"records": records}
        
        if len(rows) > max_rows:
            payload["total_record_count"] = len(rows)
            payload["message"] = (
                f"Showing first {max_rows} of {len(rows)} total records. "
                "Inform the administrator that the complete results are shown in the main table."
            )
        else:
            payload["total_record_count"] = len(rows)

        formatted_json = json.dumps(payload, indent=2)
        logger.info(f"Formatted database results into JSON for LLM (Length: {len(formatted_json)} characters).")
        return formatted_json

    @classmethod
    def format_client_response(
        cls,
        query: str,
        generated_sql: str,
        columns: List[str],
        rows: List[List[Any]],
        summary: str,
        execution_time_ms: float,
        llm_metadata: Dict[str, Any] | None = None
    ) -> Dict[str, Any]:
        """
        Aggregates query parameters, execution latency, visualization helpers,
        and PII-masked data into a production-grade response schema.
        """
        masked_rows = []
        formatted_rows = []
        chart_data = []

        # Process row list: mask PII and format values
        for row in rows:
            masked_row = []
            formatted_row = []
            row_dict = {}
            
            for col, val in zip(columns, row):
                # 1. Apply Masking
                m_val = mask_confidential_value(col, val)
                masked_row.append(m_val)
                row_dict[col] = m_val
                
                # 2. Localized presentation format
                f_val = format_localization_value(col, m_val)
                formatted_row.append(f_val)
                
            masked_rows.append(masked_row)
            formatted_rows.append(formatted_row)
            chart_data.append(row_dict)

        # Classify query response type and suggest visual graphs
        response_type = "text"
        visualization = {"suggested": "none", "chart_ready_data": []}

        if rows:
            response_type = "table"
            # Attempt to discover numerical and categorical columns for graph suggestions
            num_cols = []
            cat_cols = []
            
            for col, val in zip(columns, rows[0]):
                if isinstance(val, (int, float)):
                    num_cols.append(col)
                else:
                    cat_cols.append(col)
            
            if num_cols and cat_cols:
                visualization["chart_ready_data"] = chart_data
                response_type = "chart"
                
                # Determine visualization type based on column semantics
                time_keywords = ("month", "date", "year", "created_at", "payment_date")
                if any(any(tk in col.lower() for tk in time_keywords) for col in cat_cols):
                    visualization["suggested"] = "line"
                elif len(rows) == 1 or (len(rows) <= 3 and "pct" in num_cols[0].lower()):
                    visualization["suggested"] = "pie"
                else:
                    visualization["suggested"] = "bar"

        # Build output payload
        return {
            "query": query,
            "generated_sql": generated_sql,
            "columns": columns,
            "raw_rows": masked_rows,            # PII Masked (safe for serialization)
            "formatted_rows": formatted_rows,  # Reader-friendly (dates/currency formatted)
            "summary": summary,
            "response_type": response_type,
            "visualization": visualization,
            "execution_metadata": {
                "db_latency_ms": execution_time_ms,
                "model_name": llm_metadata.get("model_name", "unknown") if llm_metadata else "unknown",
                "tokens": llm_metadata.get("tokens", {}) if llm_metadata else {},
                "prompt_version": llm_metadata.get("prompt_version", "unknown") if llm_metadata else "unknown",
                "confidence_score": 1.0 if rows else 0.8
            }
        }
