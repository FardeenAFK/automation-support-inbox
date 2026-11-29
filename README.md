# Support inbox

Sorts every customer email, drafts the reply from your own help articles, and queues it for a person to approve.

![The tool running on its sample data](docs/demo.gif)

## Why this is useful

**Who it is for.** Any business that answers customer email: utilities, shops, software, clinics.

**What goes wrong by hand.** Staff read every email, look up the answer and type a reply that has been typed a hundred times before. Urgent emails wait in the same queue as routine ones, and the quality of the answer depends on who picked it up.

**What changes.** Every email is sorted by topic and urgency, and a reply is drafted from your own help articles. Complaints, vulnerable customers, safety issues and anything the tool is unsure about go to a person with the reason. Nothing is sent without a person approving it.

Octopus Energy's CEO said in 2023 that about a third of its customer emails were drafted this way, with higher customer satisfaction than hand-written replies. That figure is theirs, from what they have published, not a promise about your business.

![Three jobs done by hand become outputs made automatically](docs/how-it-works.svg)

## Try it in one minute

```bash
python3 app.py
```

Your browser opens a page with the sample data on the left. Change anything, press **Run the automation**, and the files it makes appear on the right. Nothing leaves your computer.

Or run it in the terminal with `python3 run.py`. It needs Python 3.9 or newer and nothing else. It reads `sample/` and writes to `out/`.

## What you get

- `out/queue.html`: one page with the headline numbers (emails read, replies drafted for approval, needs a person, share drafted) and the queue, most urgent first. Each card shows the topic, the urgency as a word, the help article used with its confidence, the draft reply, and the reason it was routed that way.
- `out/drafts/<n>-<name>.eml`: one reply draft per routine conversation, numbered by its place in the queue. It greets the customer by name and contains only the steps written in the matching help article. Nothing is sent.
- `out/routing.csv`: one row per email with topic, urgency, tone, the article and confidence, the route (draft for approval, needs a person, spam) and the reason.
- `out/problems.txt`: only when something could not be used, for example an email with no From: line, with the reason.

## When the data is messy

- An email with no `From:` line, or a `From:` that is not an email address, is listed in `out/problems.txt` with the reason. The other emails are still handled.
- A sender who is not in `customers.csv` still gets a reply, with a neutral "Hello," instead of a name.
- The same person writing twice becomes one conversation with one reply, and its urgency goes up.
- A complaint, a mention of a regulator, a lawyer or the press, or a vulnerable customer goes to a person even when a help article matches well. Spam is set aside with no draft.
- When no help article matches well enough, no reply is drafted; a draft only ever contains the steps written in the article.
- Anything typed in an email is shown as text in the queue page; it can never run as code.

## Sending the emails

Emails are saved as drafts (`.eml` files you can open in any mail app). `python3 send.py --dry-run` lists what would be sent. To send from your own mail account, set `SMTP_HOST`, `SMTP_USER`, `SMTP_PASS` and `SMTP_FROM` (see the top of `send.py`) and run `python3 send.py`. Without those, nothing is ever sent.

## Check that it works

```bash
python3 -m unittest discover tests
```

## To use it for real

Put one `.txt` file per incoming email in `sample/inbox/`, replace `sample/help-articles.md` with your own articles (a `## Title` and numbered steps each) and export your customer list to `sample/customers.csv`. The topic keywords, the words that send an email to a person and the confidence needed for a draft are plain lists at the top of `run.py`. A person reads and approves every draft before it goes anywhere.

## Where the idea comes from

This is my own working build of the kind of automation Octopus Energy described publicly, where replies to customer emails are drafted automatically and a member of staff checks and sends them; its CEO said in 2023 that about a third of emails were handled this way, with higher customer satisfaction than hand-written replies. [Read their announcement](https://octopus.energy/press/more-news-press-releases/octopus-energy-s-ai-trial-wins-customer-approval/).

I did not build their system and have not worked with them. The sample emails here are made up. This build matches emails to your help articles by word statistics, not by a language model.

More automations: [afk-automations](https://github.com/FardeenAFK/afk-automations)
