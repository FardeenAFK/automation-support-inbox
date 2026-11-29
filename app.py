"""Open this automation on a local screen:  python3 app.py"""
from ui import serve

serve('Support inbox', 'Sorts every customer email, drafts the reply from your own help articles, and queues it for a person to approve.', ['Read the inbox', 'Match each email to a help article', 'Queue drafts for approval'])
