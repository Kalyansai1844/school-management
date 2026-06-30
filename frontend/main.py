import streamlit as st
import pandas as pd
from frontend.utils.api_client import SchoolAPIClient

# Configure page layout and icon
st.set_page_config(
    page_title="AI School Assistant",
    page_icon="🎓",
    layout="wide",
    initial_sidebar_state="expanded"
)

# CSS injections for rich aesthetics and dark/light styling consistency
st.markdown("""
<style>
    /* Custom main panel font */
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;600;700&display=swap');
    html, body, [class*="css"] {
        font-family: 'Inter', sans-serif;
    }
    
    /* Premium Header Gradient */
    .premium-header {
        background: linear-gradient(135deg, #4A00E0 0%, #8E2DE2 100%);
        padding: 2rem;
        border-radius: 12px;
        color: white;
        text-align: center;
        margin-bottom: 2rem;
        box-shadow: 0 10px 20px rgba(142, 45, 226, 0.2);
    }
    .premium-header h1 {
        margin: 0;
        font-weight: 700;
        font-size: 2.5rem;
        letter-spacing: -0.5px;
    }
    .premium-header p {
        margin: 0.5rem 0 0 0;
        font-weight: 300;
        opacity: 0.9;
        font-size: 1.1rem;
    }
    
    /* Custom Message Cards */
    .user-card {
        background-color: #f0f2f6;
        border-left: 5px solid #4A00E0;
        padding: 1rem;
        border-radius: 8px;
        margin: 0.8rem 0;
    }
    .assistant-card {
        background-color: #ffffff;
        border: 1px solid #e0e0e0;
        border-left: 5px solid #00F260;
        padding: 1.2rem;
        border-radius: 8px;
        margin: 0.8rem 0;
        box-shadow: 0 4px 6px rgba(0, 0, 0, 0.02);
    }
    
    /* Dark mode adjustments for cards */
    @media (prefers-color-scheme: dark) {
        .user-card {
            background-color: #1E293B;
            border-left: 5px solid #8E2DE2;
            color: #F8FAFC;
        }
        .assistant-card {
            background-color: #0F172A;
            border: 1px solid #334155;
            border-left: 5px solid #00F260;
            color: #F8FAFC;
            box-shadow: 0 4px 6px rgba(0, 0, 0, 0.3);
        }
    }
</style>
""", unsafe_allow_html=True)

# Render Premium Header Block
st.markdown("""
<div class="premium-header">
    <h1>🎓 AI School Assistant</h1>
    <p>Ask natural language questions about fees, students, classes, and admissions</p>
</div>
""", unsafe_allow_html=True)

# Session state initialization for chat logs and prompts
if "chat_history" not in st.session_state:
    st.session_state.chat_history = []
if "input_val" not in st.session_state:
    st.session_state.input_val = ""

# Sidebar config - Schema Inspector
with st.sidebar:
    st.image("https://img.icons8.com/clouds/200/graduation-cap.png", width=150)
    st.title("Database Schema")
    st.markdown("Inspect the database tables dynamically parsed by the AI compiler.")
    
    with st.expander("🔍 Table Schema Context", expanded=False):
        schema = SchoolAPIClient.get_database_schema()
        if schema:
            st.code(schema, language="yaml")
        else:
            st.info("Dynamic schema loading unavailable. Using pre-defined schema mappings.")

    st.divider()
    st.markdown("### Configuration Info")
    st.caption("Backend: Active")
    st.caption("Validator: Enforced AST SELECT Only")

# Preset business questions
st.markdown("### 💡 Quick Queries")
cols = st.columns(4)

presets = [
    ("🏫 Vacancies in Class 1", "How many vacancies are left in Class 1?"),
    ("💰 Top Paying Schools", "Rank schools based on the total fees collected"),
    ("⚠️ Highest Outstanding Fees", "Show me students with the highest outstanding fees"),
    ("📊 Fee Structures Comparison", "Compare standard fee structures for the active year")
]

for idx, (label, prompt_text) in enumerate(presets):
    col_idx = idx % 4
    if cols[col_idx].button(label, key=f"btn_{idx}", use_container_width=True):
        st.session_state.input_val = prompt_text

# Chat input container
with st.form("chat_form", clear_on_submit=True):
    user_input = st.text_input(
        "Enter your business query:", 
        value=st.session_state.input_val,
        placeholder="e.g., Which students are outstanding on their tuition fees for more than 3 months?"
    )
    submit_button = st.form_submit_button("Send Question ⚡", use_container_width=True)

# Handle text submission
if submit_button and user_input:
    # Reset preset buffer
    st.session_state.input_val = ""
    
    with st.spinner("Analyzing question, generating queries, and retrieving data..."):
        response = SchoolAPIClient.query_assistant(user_input)
        
        # Add to history log
        st.session_state.chat_history.append({
            "user": user_input,
            "response": response
        })

# Display conversation log (in reverse order to show new responses on top)
if st.session_state.chat_history:
    st.markdown("### 💬 Conversation Log")
    for chat in reversed(st.session_state.chat_history):
        # User message
        st.markdown(f'<div class="user-card"><b>👤 Administrator:</b><br/>{chat["user"]}</div>', unsafe_allow_html=True)
        
        # Assistant message
        resp = chat["response"]
        if "error" in resp:
            st.error(resp["message"])
        else:
            summary_html = f"""
            <div class="assistant-card">
                <b>🎓 AI Assistant:</b><br/>
                {resp['summary']}
                <br/><small style='color: gray;'>Processed in {resp['execution_time_ms']}ms</small>
            </div>
            """
            st.markdown(summary_html, unsafe_allow_html=True)
            
            # Formulate result dataframes
            cols = resp.get("columns", [])
            rows = resp.get("rows", [])
            
            if cols and rows:
                df = pd.DataFrame(rows, columns=cols)
                st.dataframe(df, use_container_width=True)
            
            # Collapsible query details panel
            with st.expander("🛠️ Show SQL Translation & Execution Logs", expanded=False):
                st.markdown("**Executed SQL Query:**")
                st.code(resp.get("generated_sql", ""), language="sql")
else:
    st.info("No queries submitted yet. Select a quick query above or type a natural language prompt to begin.")
