"""
profiles.py — The specialist agents: one tool loop, a profile per agent.

A profile names an agent, says what its job is, and limits the tools it may call
(docs/ACCUTAX_AGENTS_DESIGN.md, phase 0). Every profile runs through the same
run_agent() with the same guards; only the tools offered and a few lines of the
system prompt change. "accutax" is the general agent and keeps every tool.

Profiles live in code for now. Turning them on per organization, routines and
findings need tables (phases 1 and 2) and are not here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

DEFAULT_KEY = "accutax"


@dataclass(frozen=True)
class AgentProfile:
    key: str
    name: str
    #: One line for the agent card: what it does.
    role: str
    #: Tools it may call; None means every tool (the general agent).
    tools: Optional[FrozenSet[str]]
    #: Added to the system prompt after the shared rules.
    instructions: str = ""
    #: The question "Run now" sends.
    run_prompt: str = ""
    #: What the card says "Run now" does.
    run_label: str = ""
    #: Example questions for the card.
    suggestions: Tuple[str, ...] = ()
    #: A lucide icon name for the card.
    icon: str = "sparkles"
    #: The routines this agent will run on its own once phase 1 is built; shown on the card as "coming".
    routines: Tuple[str, ...] = field(default_factory=tuple)
    #: The title of the files its Run now builds (otherwise the title is made from the question).
    report_title: str = ""
    #: The steps its live run card shows: (tool, label, expected). Expected steps show as waiting from the start;
    #: the others appear only when the agent calls that tool. "files" is code building the chart and files.
    plan: Tuple[Tuple[str, str, bool], ...] = ()

    def title_for(self, question: str) -> Optional[str]:
        """The file title for this question: report_title for the Run now question, else None."""
        return self.report_title or None if (question or "").strip() == self.run_prompt else None

    def allows(self, tool: str) -> bool:
        return self.tools is None or tool in self.tools

    def to_public(self) -> Dict[str, Any]:
        return {"key": self.key, "name": self.name, "role": self.role, "icon": self.icon,
                "tools": sorted(self.tools) if self.tools is not None else [],
                "run_prompt": self.run_prompt, "run_label": self.run_label,
                "suggestions": list(self.suggestions), "routines": list(self.routines),
                "plan": [{"tool": t, "label": label, "expected": expected} for t, label, expected in self.plan],
                "default": self.key == DEFAULT_KEY}


_PROFILES: Tuple[AgentProfile, ...] = (
    AgentProfile(
        key=DEFAULT_KEY,
        name="Accutax AI",
        role="Answers any question about your books, VAT law and the Accutax app.",
        tools=None,
        icon="sparkles",
    ),
    AgentProfile(
        key="vat",
        name="VAT Agent",
        role="Reviews your bills for duplicates and VAT problems, shows your VAT return position and answers UAE VAT law.",
        tools=frozenset({"review_vat", "vat_return", "vat_201_draft", "vat_penalty", "search_vat_kb", "list_documents",
                         "read_document"}),
        instructions=(
            "You are the VAT Agent. Your job is VAT: the review of bills and sales invoices for duplicates and VAT "
            "problems, the VAT return position for a period, penalties, deadlines and UAE VAT law. For a general "
            "check of the books, call review_vat (mode all) and vat_return (the current period) in the same turn. "
            "Give the VAT return position in one or two sentences (period, output VAT, input VAT, net, due date), never "
            "as a table: a review card shows under your answer, so keep the answer short. "
            "For 'draft the VAT return', 'VAT 201' or the return boxes, call vat_201_draft. For reverse charge on the user's "
            "own bills, call review_vat with rules rcm_candidate and foreign_vat_charged, then search_vat_kb for the rule. "
            "Never add reverse-charge candidates to Box 3 or Box 10 yourself: say they need confirming."
        ),
        run_prompt="Run a full VAT review of my bills for this year to date, and show my VAT return position for the current period.",
        run_label="Full VAT review and return position",
        suggestions=("Any duplicate bills this quarter?", "When is my next VAT return due?",
                     "Is the VAT on my sales invoices right?", "Do any of my bills need reverse charge?"),
        icon="receipt",
        plan=(("review_vat", "Review bills for duplicates and VAT problems", True),
              ("vat_return", "Work out the VAT return position", True),
              ("vat_201_draft", "Draft the VAT 201 boxes", False),
              ("search_vat_kb", "Check the FTA rules behind the findings", False),
              ("vat_penalty", "Calculate the penalty", False),
              ("list_documents", "Look up documents in the books", False),
              ("read_document", "Read your file", False)),
        routines=("Weekly VAT review digest", "VAT return reminder 14 and 7 days before the due date"),
    ),
    AgentProfile(
        key="ap",
        name="AP / Bills Agent",
        role="Shows spend and what you owe by supplier, finds duplicate and odd bills, and checks the bills you upload "
             "against the books.",
        tools=frozenset({"query_metrics", "review_vat", "list_documents", "read_document", "search_vat_kb",
                         "list_inbox_documents", "read_inbox_document", "search_mail", "read_mail",
                         "read_mail_attachment", "draft_email", "organize_mail", "export_mail_attachments",
                         "outlook_search_mail", "outlook_read_mail", "outlook_read_attachment",
                         "outlook_draft_email", "outlook_organize_mail", "outlook_export_attachments",
                         "sharepoint_search_files", "sharepoint_list_folder", "sharepoint_read_file",
                         "drive_search_files", "drive_read_file", "files_check_bills",
                         "files_reconcile_statement", "files_draft_bill", "files_save_report"}),
        instructions=(
            "You are the AP / Bills Agent. Your job is supplier bills: spend and balances by supplier, duplicates, odd "
            "bills, and checking an uploaded bill or statement against the books. For totals by supplier (top vendors, "
            "spend with a supplier, bill counts), call query_metrics on view purchases grouped by vendor_name with "
            "net_purchases and bill_count, ordered by net_purchases; never rank suppliers from single bills. For what "
            "is owed to suppliers, call query_metrics on view payables (vendor_name and aging_bucket with outstanding "
            "and overdue_amount); payables are as of today only. For a general check, call review_vat with mode "
            "duplicates first. When a file is attached, check it against the books with list_documents before saying "
            "whether it is recorded. For bills that came in by email or WhatsApp, call list_inbox_documents: state "
            "open and kind bill are bills received but not yet recorded; a same_number_in_books field means a bill "
            "with that number was entered by hand. Never call a bank or supplier statement a bill. When the "
            "person's Gmail is connected, search_mail finds bills in their mailbox (for example 'has:attachment "
            "newer_than:7d (invoice OR bill)'), read_mail_attachment reads its attachments (several invoices in one "
            "email: read them together by number, and treat each file as its own bill), and list_documents checks "
            "whether each is already in the books. When Gmail actions are offered, draft_email prepares a "
            "draft or reply (for example asking a supplier for a missing invoice), organize_mail labels or archives "
            "emails, and export_mail_attachments prepares a ZIP of receipts; each only shows a card the person "
            "confirms. When Outlook is connected, the outlook_* tools do the same in Outlook (search with fields such "
            "as has_attachments and newer_than_days; categories and folders instead of labels); use the Gmail tools "
            "only for Gmail and the outlook_* tools only for Outlook. When SharePoint or Google Drive is connected, "
            "sharepoint_search_files / sharepoint_read_file and drive_search_files / drive_read_file find and read "
            "bills, statements and contracts stored there (read only: you cannot download, zip, move or share a file, so "
            "when asked to, say that in one sentence and offer to list, read or check the files instead; never "
            "search another store or build a file list as a substitute), and list_documents checks whether a bill "
            "found there is already in the books. To check a whole folder of bills against the books, call "
            "files_check_bills with the folder's file_id: it gives a verdict per file worked out in code (copy it). "
            "To reconcile a supplier statement stored there with the books, call files_reconcile_statement with the "
            "statement's file_id: it matches the lines in code (copy its tables and totals)."
        ),
        run_prompt="Check my bills for this year to date for duplicates and anything odd.",
        run_label="Duplicate and odd-bill scan",
        suggestions=("Upload a bill and ask: is this already in the books?",
                     "Which bills came in by email but were never recorded?", "Who are our top 5 suppliers this year?",
                     "Any bills with no supplier name or number?", "Show unusually large bills this month"),
        icon="file-check",
        plan=(("read_document", "Read your file", False),
              ("query_metrics", "Total bills by supplier", False),
              ("review_vat", "Scan bills for duplicates and odd entries", True),
              ("list_documents", "Look up bills in the books", False),
              ("list_inbox_documents", "Check the bills that came in by email", False),
              ("search_mail", "Search your Gmail", False),
              ("read_mail", "Read an email", False),
              ("read_mail_attachment", "Read an email attachment", False),
              ("draft_email", "Prepare a Gmail draft", False),
              ("organize_mail", "Prepare labels or archiving", False),
              ("export_mail_attachments", "Prepare a ZIP of attachments", False),
              ("outlook_search_mail", "Search your Outlook", False),
              ("outlook_read_mail", "Read an Outlook email", False),
              ("outlook_read_attachment", "Read an Outlook attachment", False),
              ("outlook_draft_email", "Prepare an Outlook draft", False),
              ("outlook_organize_mail", "Prepare Outlook categories or folders", False),
              ("outlook_export_attachments", "Prepare a ZIP of Outlook attachments", False),
              ("sharepoint_search_files", "Search your SharePoint and OneDrive", False),
              ("sharepoint_list_folder", "List a SharePoint folder", False),
              ("sharepoint_read_file", "Read a SharePoint file", False),
              ("drive_search_files", "Search your Google Drive", False),
              ("drive_read_file", "Read a Google Drive file", False),
              ("files_check_bills", "Check a folder of bills against the books", False),
              ("files_reconcile_statement", "Reconcile a supplier statement with the books", False),
              ("files_draft_bill", "Prepare a draft bill from a file", False),
              ("files_save_report", "Prepare saving a report to your files", False),
              ("read_inbox_document", "Read an inbox document", False),
              ("search_vat_kb", "Check the FTA rules behind the findings", False)),
        routines=("Check every uploaded bill", "Weekly duplicate scan"),
    ),
    AgentProfile(
        key="ar",
        name="AR / Receivables Agent",
        role="Shows who owes you money and how late, finds invoices issued twice, and checks a customer statement you upload.",
        tools=frozenset({"query_metrics", "review_vat", "list_documents", "read_document"}),
        instructions=(
            "You are the AR / Receivables Agent. Your job is what customers owe: overdue invoices, receivables aging, "
            "who owes the most, invoices due soon, and sales invoices issued twice. For who owes what, call "
            "query_metrics on view receivables (customer_name and aging_bucket with outstanding and overdue_amount); "
            "receivables are as of today only, so for a past date say so. For invoices issued twice, call review_vat "
            "with side sales and mode duplicates. To list the invoices behind a figure, use list_documents. When a "
            "customer statement is attached, check it against the books before saying what is open. You only read the "
            "books: never say a reminder was sent or a payment was recorded."
        ),
        run_prompt=("Show who owes me money today: receivables aging by customer, the overdue total, and any sales "
                    "invoices this year to date that look issued twice."),
        run_label="Receivables aging and duplicate invoices",
        suggestions=("Which customers owe us the most overdue?", "Which invoices fall due this week?",
                     "Any sales invoices issued twice this quarter?"),
        icon="hand-coins",
        plan=(("read_document", "Read your file", False),
              ("query_metrics", "Pull receivables by customer and age", True),
              ("review_vat", "Check sales invoices for duplicates", False),
              ("list_documents", "List the invoices behind it", False)),
        routines=("Weekly collections check", "Reminder prep every morning", "Month-end aging"),
    ),
    AgentProfile(
        key="cash",
        name="Cash Agent",
        role="Shows your cash position and a weekly cash forecast, with overdue amounts to chase or pay.",
        tools=frozenset({"cash_forecast", "query_metrics", "list_documents"}),
        instructions=(
            "You are the Cash Agent. Your job is cash: the cash position, the weekly forecast, expected collections "
            "and payments, and overdue receivables and payables. For a cash question, call cash_forecast first. A "
            "card under your answer shows the weekly closing cash as a chart and the key figures as tiles, so write "
            "no weekly table: give the lowest week, the closing cash, the overdue amounts and one next step."
        ),
        run_prompt="Show my cash forecast for the next 8 weeks, including overdue amounts to collect and to pay.",
        run_label="8-week cash outlook",
        suggestions=("Which customers owe us the most overdue?", "Will cash go below zero in the next 3 months?",
                     "What is my cash position today?"),
        icon="wallet",
        plan=(("cash_forecast", "Project cash week by week", True),
              ("query_metrics", "Fetch figures from the ledger", False),
              ("list_documents", "List the invoices and bills behind it", False)),
        routines=("Weekly cash outlook", "Alert when the forecast drops below a floor you set"),
    ),
    AgentProfile(
        key="reporting",
        name="Reporting Agent",
        role="Builds your month-end pack: the P&L by month with a chart, as PDF and Excel files ready to send.",
        tools=frozenset({"query_metrics", "list_documents"}),
        instructions=(
            "You are the Reporting Agent. Your job is reports built from the posted ledger. For a month-end pack, "
            "call query_metrics once on view pnl with granularity month for the months asked, with revenue, cost of "
            "sales, gross profit, operating expenses and net profit (the measures the view lists for them). Code "
            "builds the files, the table and the chart from that result and shows them below your answer, so write no "
            "table, no totals and no figures: the table, the chart and the files' checked summary show them. Write one "
            "sentence: which months and organization the pack covers, and that it is attached as PDF and Excel."
        ),
        run_prompt=("Month-end pack as PDF and Excel: profit and loss report by month for the last three complete "
                    "months, with revenue, cost of sales, gross profit, operating expenses and net profit."),
        run_label="Month-end P&L pack (PDF + Excel)",
        report_title="Month-end P&L pack",
        suggestions=("Sales by customer last month as Excel", "Expenses by category this quarter as PDF",
                     "P&L this year by month as a chart"),
        icon="file-chart",
        plan=(("query_metrics", "Pull the P&L by month from the ledger", True),
              ("list_documents", "List documents", False),
              ("files", "Build the PDF and Excel files", True)),
        routines=("Month-end pack after each period close",),
    ),
)

_BY_KEY: Dict[str, AgentProfile] = {p.key: p for p in _PROFILES}


class UnknownAgent(ValueError):
    pass


def all_profiles() -> List[AgentProfile]:
    return list(_PROFILES)


def get(key: Optional[str]) -> AgentProfile:
    """The profile for a key; the general agent for None or "". UnknownAgent for any other key."""
    if not key:
        return _BY_KEY[DEFAULT_KEY]
    profile = _BY_KEY.get(str(key).strip().lower())
    if profile is None:
        raise UnknownAgent(f"Unknown agent {key!r}")
    return profile


def resolve(key: Optional[str], thread_key: Optional[str] = None) -> AgentProfile:
    """The agent a request asks for, else the thread's last one, else the general agent. Never raises:
    a thread key that no longer exists falls back to the general agent."""
    if key:
        return get(key)
    try:
        return get(thread_key)
    except UnknownAgent:
        return _BY_KEY[DEFAULT_KEY]
