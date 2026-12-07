
import streamlit as st
import pandas as pd
import json
import os
import re
from collections import Counter
from groq import Groq
from dotenv import load_dotenv

load_dotenv()

st.set_page_config(
    page_title="Course Feedback Summarizer",
    page_icon="📚",
    layout="wide"
)

REQUIRED_COLUMNS = [
    "response_id",
    "course",
    "faculty_rating",
    "content_rating",
    "comment"
]

THEMES = ["pace", "clarity", "examples", "assessment", "other"]

# Remove abusive comments from AI analysis
ABUSIVE_WORDS = {
    "idiot", "stupid", "useless", "hate", "fool"
}


# Get Groq API key
def get_api_key():
    try:
        key = st.secrets.get("GROQ_API_KEY", "")
        if key:
            return key
    except Exception:
        pass

    return os.getenv("GROQ_API_KEY", "")


# Basic student-name redaction
def redact_names(comment):
    return re.sub(
        r"\b(?:Mr|Mrs|Ms|Miss|Dr|Prof)\.?\s+[A-Z][a-z]+",
        "[REDACTED]",
        str(comment)
    )


# Check abusive words
def is_abusive(comment):
    words = set(
        re.findall(r"[a-zA-Z']+", str(comment).lower())
    )
    return bool(words & ABUSIVE_WORDS)


# Extract JSON from AI response
def extract_json(response):
    text = response.strip()

    text = re.sub(
        r"^```(?:json)?\s*|\s*```$",
        "",
        text,
        flags=re.IGNORECASE
    )

    start = text.find("{")
    end = text.rfind("}")

    if start == -1 or end == -1:
        raise ValueError("Invalid JSON response from AI")

    return json.loads(text[start:end + 1])


# Call Groq API
def call_groq(client, prompt):

    response = client.chat.completions.create(
        model="openai/gpt-oss-120b",
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a course feedback analyst. "
                    "Follow the requested JSON format. "
                    "Never invent student quotations."
                )
            },
            {
                "role": "user",
                "content": prompt
            }
        ],
        temperature=0.2,
        response_format={"type": "json_object"}
    )

    return extract_json(
        response.choices[0].message.content
    )


# Analyse student comments
def analyse_feedback(client, df):

    records = []

    for row in df[["course", "comment"]].to_dict("records"):

        original = str(row["comment"]).strip()

        if not original:
            continue

        if is_abusive(original):
            continue

        safe_comment = redact_names(original)

        records.append({
            "course": str(row["course"]),
            "comment": safe_comment
        })

    if not records:
        raise ValueError("No valid comments available for analysis.")

    classified = []

    # Send comments in small batches
    for i in range(0, len(records), 20):

        batch = records[i:i + 20]

        prompt = f"""
Classify each student comment into one theme:

pace, clarity, examples, assessment, other.

Return JSON:

{{
  "items": [
    {{
      "comment": "exact input comment",
      "theme": "clarity"
    }}
  ]
}}

Rules:
1. Classify every comment.
2. Copy comments exactly.
3. Use only the five themes.
4. Do not invent comments.

Comments:
{json.dumps(batch, ensure_ascii=False)}
"""

        result = call_groq(client, prompt)

        for item in result.get("items", []):

            if not isinstance(item, dict):
                continue

            comment = item.get("comment")
            theme = item.get("theme")

            if (
                isinstance(comment, str)
                and theme in THEMES
            ):
                classified.append({
                    "comment": comment,
                    "theme": theme
                })

    allowed = {r["comment"] for r in records}

    classified = [
        item for item in classified
        if item["comment"] in allowed
    ]

    if not classified:
        raise ValueError("AI did not return valid classifications.")

    # Theme counts calculated using Python
    theme_counts = Counter(
        item["theme"] for item in classified
    )

    prompt = f"""
Analyse the classified course feedback.

Return JSON in this format:

{{
  "strengths": [
    {{
      "point": "Strength description",
      "quote": "exact student quote"
    }}
  ],
  "issues": [
    {{
      "point": "Issue description",
      "quote": "exact student quote"
    }}
  ],
  "action_points": [
    "Action 1",
    "Action 2"
  ]
}}

Rules:
1. Give exactly 3 strengths.
2. Give exactly 3 issues.
3. Give exactly 2 action points.
4. Quotes must be copied word-for-word.
5. Never invent quotations.
6. Do not include abusive text.
7. Action points must help faculty improve next semester.

Feedback:
{json.dumps(classified, ensure_ascii=False)}
"""

    summary = call_groq(client, prompt)

    # Verify every quote against original uploaded comments
    original_comments = df["comment"].dropna().astype(str).tolist()

    for section in ["strengths", "issues"]:

        verified = []

        for item in summary.get(section, []):

            if not isinstance(item, dict):
                continue

            quote = item.get("quote", "")

            if (
                isinstance(quote, str)
                and quote.strip()
                and any(quote in comment for comment in original_comments)
            ):
                verified.append(item)

        summary[section] = verified[:3]

    summary["action_points"] = [
        str(x)
        for x in summary.get("action_points", [])
        if isinstance(x, str)
    ][:2]

    return classified, theme_counts, summary


# Create Markdown report
def create_markdown(stats, low_share, counts, summary):

    report = "# Course Feedback Summary\n\n"

    report += "## Ratings Summary\n\n"
    report += stats.to_markdown(index=False)

    report += f"\n\nLow rating share: {low_share:.2f}%\n"

    report += "\n## Theme Counts\n"

    for theme in THEMES:
        report += (
            f"\n- {theme.title()}: "
            f"{counts.get(theme, 0)}"
        )

    report += "\n\n## Strengths\n"

    for item in summary["strengths"]:
        report += f"\n- {item['point']}\n"
        report += f"  - Quote: {item['quote']}\n"

    report += "\n## Issues\n"

    for item in summary["issues"]:
        report += f"\n- {item['point']}\n"
        report += f"  - Quote: {item['quote']}\n"

    report += "\n## Action Points\n"

    for point in summary["action_points"]:
        report += f"\n- {point}"

    return report


# Application interface
st.title("📚 Course Feedback Summarizer")

st.write(
    "Upload student feedback and generate "
    "an AI-powered course feedback report."
)

uploaded_file = st.file_uploader(
    "Upload course_feedback.csv",
    type=["csv"]
)


if uploaded_file is not None:

    try:
        df = pd.read_csv(uploaded_file)

    except Exception as e:
        st.error(f"Unable to read CSV: {e}")
        st.stop()

    # Validate CSV
    if df.empty:
        st.error("CSV file is empty.")
        st.stop()

    missing = [
        col for col in REQUIRED_COLUMNS
        if col not in df.columns
    ]

    if missing:
        st.error(f"Missing columns: {missing}")
        st.stop()

    # Validate ratings
    for col in ["faculty_rating", "content_rating"]:

        df[col] = pd.to_numeric(
            df[col],
            errors="coerce"
        )

        if (
            df[col].isna().any()
            or not df[col].between(1, 5).all()
        ):
            st.error(
                f"{col} must contain ratings from 1 to 5."
            )
            st.stop()

    df["course"] = df["course"].fillna("").astype(str).str.strip()

    if (df["course"] == "").any():
        st.error("Some course names are empty.")
        st.stop()

    df["comment"] = df["comment"].fillna("").astype(str).str.strip()

    st.success("CSV uploaded successfully!")

    # Dataset preview
    st.subheader("Dataset Preview")

    st.dataframe(
        df.head(20),
        use_container_width=True
    )

    st.write("Total responses:", len(df))

    # Calculate ratings using Pandas
    st.subheader("Ratings Summary")

    stats = (
        df.groupby("course")
        .agg(
            responses=("response_id", "count"),
            average_faculty_rating=("faculty_rating", "mean"),
            average_content_rating=("content_rating", "mean")
        )
        .round(2)
        .reset_index()
    )

    low_rows = (
        df["faculty_rating"].between(1, 2)
        | df["content_rating"].between(1, 2)
    )

    low_share = low_rows.mean() * 100

    col1, col2, col3 = st.columns(3)

    col1.metric("Total Responses", len(df))

    col2.metric(
        "Average Faculty Rating",
        f"{df['faculty_rating'].mean():.2f}/5"
    )

    col3.metric(
        "Low Rating Share",
        f"{low_share:.2f}%"
    )

    st.dataframe(stats, use_container_width=True)

    st.info(
        "Only synthetic or non-confidential data should be uploaded. "
        "Blank and flagged abusive comments are excluded from AI analysis."
    )

    # Generate AI summary
    if st.button("Generate AI Summary", type="primary"):

        api_key = get_api_key()

        if not api_key:
            st.error(
                "Groq API key not found. "
                "Configure GROQ_API_KEY in .env or Streamlit Secrets."
            )
            st.stop()

        try:

            client = Groq(api_key=api_key)

            with st.spinner("Analysing feedback..."):

                classified, counts, summary = analyse_feedback(
                    client,
                    df
                )

            st.session_state["result"] = {
                "classified": classified,
                "counts": dict(counts),
                "summary": summary,
                "stats": stats,
                "low_share": low_share
            }

        except Exception as e:
            st.error(f"AI Error: {e}")

    # Display AI results
    if "result" in st.session_state:

        result = st.session_state["result"]

        st.subheader("Theme Counts")

        chart = pd.DataFrame({
            "Theme": THEMES,
            "Count": [
                result["counts"].get(t, 0)
                for t in THEMES
            ]
        })

        st.bar_chart(
            chart.set_index("Theme")
        )

        st.subheader("AI Summary")

        st.markdown("### 3 Strengths")

        for item in result["summary"]["strengths"]:
            st.write("•", item["point"])
            st.caption("Quote: " + item["quote"])

        st.markdown("### 3 Issues")

        for item in result["summary"]["issues"]:
            st.write("•", item["point"])
            st.caption("Quote: " + item["quote"])

        st.markdown("### 2 Action Points")

        for point in result["summary"]["action_points"]:
            st.write("•", point)

        # Download Markdown
        markdown = create_markdown(
            result["stats"],
            result["low_share"],
            result["counts"],
            result["summary"]
        )

        st.download_button(
            label="Download Summary as Markdown",
            data=markdown,
            file_name="course_feedback_summary.md",
            mime="text/markdown"
        )

else:

    st.info("Please upload your course_feedback.csv file.")
