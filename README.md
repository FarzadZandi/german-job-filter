<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/header-mobile-dark.svg">
  <source media="(max-width: 600px)" srcset="docs/header-mobile-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/header-dark.svg">
  <img src="docs/header-light.svg" width="100%" alt="German Job Filter. Animation: job ads pass a filter and land in the matching CV family, in the list for jobs that need more German, or among those left out.">
</picture>

Finds jobs in Germany, reads each ad and matches it to **your own CV**, or to several **CV families**: the directions you apply in, each with its own CV.

Claude or ChatGPT sets it up for you. It reads your CV, searches the web for jobs that fit you, also under job names you may not know, and suggests open jobs. The German Job Filter then keeps finding and sorting new ones.

It finds and sorts jobs. It does not write applications or send anything to employers.

**[Start here](#start-here)** · **[Install](#install-and-search)** · **[Where the jobs come from](#where-the-jobs-come-from)** · **[How it works](#how-it-works)** · **[Details](#details)**

## Start here

Open a new chat in [Claude](https://claude.ai/new) or [ChatGPT](https://chatgpt.com/) with web search on, attach your CV, and send this prompt. Change the last two lines:

```text
Open https://raw.githubusercontent.com/FarzadZandi/german-job-filter/main/START_HERE.md and follow it.
My CV is attached.
I want: CV families
Job names I have in mind: none
```

If it cannot open the link, attach the file [START_HERE.md](START_HERE.md) to the chat.

| You write | What you get |
|---|---|
| `I want: CV families` | The assistant decides how many CV families you need, and which. Good if you use different CVs for different kinds of jobs |
| `I want: one CV` | The assistant finds what your CV is strongest in and sets up one family. Every job is matched to this CV |

In both cases it:

1. reads your CV and asks a few questions once, such as your towns and your German level,
2. searches the web for real job ads and collects the names employers use for work you can do,
3. suggests open jobs with links, why each fits and what is missing,
4. gives you a block of text that sets up the German Job Filter.

Your CV goes to the AI service you choose. Your address, phone number and photo are not needed, so you can remove them first.

## Install and search

You need Python 3.11 or newer ([Windows](https://www.python.org/downloads/windows/), [Mac](https://www.python.org/downloads/macos/)).

1. Download this repository (green **Code** button, **Download ZIP**) and unpack it.
2. Double-click **`Start (Windows).bat`** or **`Start (Mac).command`**. On a Mac, right-click it and choose **Open** the first time. A page opens in your browser.
3. Paste the block from Claude or ChatGPT into step 1. The page also has the prompt, ready to copy with your choice and your job names in it.
4. Click **Search**. Your jobs appear on the page and in Excel, already matched.

**Mark each job.** Under every job are **Applied** and **Not interested**. **Applied** asks which CV you used, the date and an optional note. Either button takes the job off the list (Undo puts it back) and moves it to the sheet REMOVED in the Excel lists. Applications appear in step 4, where you change their status when you hear back: Applied, Interview, Rejected, Offer or Withdrawn. `out/applications.xlsx` holds every job you took off the list, with its title, employer, the full description of the ad, the proposed CV family, whether it has one, the CV you used, the status, the date it was found and the date you applied.

The app opens in a window of its own (Edge or Chrome in app mode; otherwise your usual browser). On Windows the
first start also makes a **German Job Filter** shortcut with the app's logo in the folder; pin it to the taskbar.

**Close the app** with **Close the app** at the top of the page, or **Alt+Q**. It is the same as Ctrl+C in the app's window: a running search stops and keeps what it has read.

**Add job names at any time.** Type them on the page, for example `Reporting Analyst, Controller`. Each goes to the CV family it fits best, or to the one you choose, and the next search includes it.

**Without an AI service:** choose **With one CV for everything**, then **Read my CV**. Your computer takes the titles, skills and tools it recognises. This way does not look for other job names.

<details>
<summary><b>See the page</b></summary>
<br>

<img src="docs/page.png" width="700" alt="The page in three steps: start here, search, and your jobs grouped by CV family. The jobs shown are made up.">

The jobs in this picture are made up.

</details>

## Where the jobs come from

| Source | What it gives | On by default |
|---|---|---|
| **[Jobsuche of the Bundesagentur für Arbeit](https://www.arbeitsagentur.de/jobsuche/)** | Germany's public employment service: jobs, internships, apprenticeships and working student jobs | Yes |
| The employer's own page | The full text, when the Jobsuche only links to it | Yes |
| Career pages of employers you choose | Every job the page lists, if the list is a plain web page | When you add one |
| Company boards on [Greenhouse](https://www.greenhouse.com), [Lever](https://www.lever.co), [Ashby](https://www.ashbyhq.com) or [SmartRecruiters](https://www.smartrecruiters.com) | Jobs in Germany of companies you choose | When you add one |
| Job portals of large employers ([list](jobfilter/data/employers.csv)) | Jobs within your distance (or in all of Germany) from employers that post many jobs only on their own portal, on Workday, SuccessFactors, Personio or Greenhouse, and the career pages of employers based near you | When you tick it under **More places to search** |
| Links you paste | Single jobs you found, from the Jobsuche or an employer's page | When you add one |
| A CSV file | Jobs you exported yourself, for example from Indeed | When you add one |

**XING, LinkedIn, StepStone, Indeed, Glassdoor, kununu and Monster** do not allow programs to read them, so the filter never opens them. Paste a link from one, and it looks for the same job in the Jobsuche. If the job is not there, paste the ad's text. In [Start here](#start-here), Claude or ChatGPT also searches the web, including job boards it can read.

This project is not affiliated with the Bundesagentur für Arbeit or any of these companies.

## How it works

```mermaid
flowchart LR
    CV["Your CV and<br/>job names"] --> AI["Claude or ChatGPT<br/>+ START_HERE.md"]
    WEB["Web search for<br/>job ads"] --> AI
    AI --> S["Suggested<br/>open jobs"]
    AI --> F["One CV or<br/>CV families"]
    BA["arbeitsagentur.de<br/>Jobsuche"] --> R["Read each<br/>new ad"]
    F --> M{"Match"}
    R --> M
    M --> P["Priority"]
    M --> V["Review"]
    M --> D["German required"]
    M --> X["Left out,<br/>with the reason"]
```

Claude or ChatGPT is used only for the setup. In each search, fixed rules on your computer read the ads, so a search costs nothing and every decision can be explained.

## Details

<details>
<summary><b>What a CV family is, and how many you need</b></summary>
<br>

A CV family is one direction you apply in with its own CV, for example "Data analysis" and "Online marketing". Each has job titles to search for and words that show the field.

- **One** is right when all your applications use the same CV.
- **Two to four** suit most people who apply in different directions.
- **20** is the limit. Two families that would start with the same strengths are usually one.

Two complete examples: [a nurse](examples/nurse.yaml) and [an analyst who also does marketing](examples/analyst_and_marketing.yaml).

</details>

<details>
<summary><b>How a job is sorted</b></summary>
<br>

```mermaid
flowchart TD
    A["Job ad"] --> G{"Kind of job, level and<br/>excluded titles fit?"}
    G -- no --> D["DROPPED"]
    G -- yes --> F["Score every CV family"]
    F --> L{"Asks for more German<br/>than you have?"}
    L -- yes --> DE["DE Required"]
    L -- no --> T{"One of your titles<br/>in the job title?"}
    T -- yes --> PR["PRIORITY"]
    T -- no --> R["REVIEW"]
```

| List | What is in it |
|---|---|
| `PRIORITY` | The title is one of yours, and the score is 12 or more |
| `REVIEW` | The text fits but the title does not, or the match is weak |
| `DE Required` | Asks for very good German, and you entered B2 or lower |
| `Academische` | Doctoral, research and professorship positions |
| `DROPPED` | Left out, with the rule and the word that decided it |

Extra checks:

- **Employers you never want** are left out before their ads are read. Staffing agencies are marked, or left out if you choose so.
- **No field work or frequent travel** leaves out field sales titles and moves ads with much travel to `REVIEW`.
- **The same ad** posted again under another title or town is marked.
- **An ad without readable text** is marked, so that you open it yourself.
- **A job you added yourself** is never left out.

Points come from the best matching CV family, your titles, your tasks and your tools. Other families never add points. The column `secondary_cv_family` shows a close second.

</details>

<details>
<summary><b>What it reads in each ad</b></summary>
<br>

| Column | Example |
|---|---|
| `must_have` | SQL; Python; Statistik |
| `nice_to_have` | Tableau |
| `asked_tasks` | Dashboards; Stammdaten |
| `languages_asked` | Deutsch C1; Englisch B2 |
| `years_asked` | 2 |
| `not_in_profile` | Tableau |

`job_keywords.xlsx` counts what the jobs of each CV family ask for most. The page shows the frequent ones you have not entered. Click what you can really do, and the next search uses it.

The reading is done by rules and can miss or misread a line. Check the ad before you apply.

</details>

<details>
<summary><b>Your files</b></summary>
<br>

| File | Content |
|---|---|
| `my_search.yaml` | Your towns, kinds of jobs and CV families. You can edit it by hand |
| `out/jobs_vollzeit.xlsx` | All full-time jobs so far |
| `out/jobs_other.xlsx` | Part-time, working student, internship and other jobs |
| `out/job_keywords.xlsx` | What the jobs ask for, by CV family |
| `out/applications.xlsx` | The jobs you marked as applied or not interested, with their description, proposed CV, CV used, status and dates |
| `out/removed_jobs.json` | The same decisions, read by the app; keep it |
| `out/run/` | The lists of each single search |
| `seen.sqlite` | Ads already read, so that no ad is read twice |

When you change your CV families, the saved jobs are sorted again at the next search.

</details>

<details>
<summary><b>Privacy and fair use</b></summary>
<br>

- The page runs only on your computer. Your files stay there and are not part of this repository.
- The job sites receive your search words and your e-mail address, which identifies the program to them.
- If you use Claude or ChatGPT for your CV families, your CV goes to that service. **Read my CV** works without any service.
- The program waits between requests, follows `robots.txt`, stops at a site that refuses it, and never tries to get around a CAPTCHA. Please keep the waiting times.

</details>

<details>
<summary><b>Commands, Linux and more sources</b></summary>
<br>

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e .
jobfilter setup
```

| Command | What it does |
|---|---|
| `jobfilter setup` | Opens the page |
| `jobfilter check` | Checks `my_search.yaml` and lists its searches |
| `jobfilter run --max-ads 50 --since 7d` | Searches and writes the lists |
| `jobfilter add "https://..."` | Reads single jobs you found, given as links |
| `jobfilter suggest cv.docx` | Prints titles, skills and tools found in a CV |
| `jobfilter score-text --title "Data Analyst" --file ad.txt` | Scores a saved ad and prints every reason |

Career pages are added on the page. **Large employers:** tick *Also search the job portals of large employers near my
places* (or set `employer_portals: true` in `my_search.yaml`). [`jobfilter/data/employers.csv`](jobfilter/data/employers.csv)
lists about 200 employers in Germany (DAX, MDAX, the largest private and public employers, and many in
Baden-Württemberg) with their job portal. Those marked `searched` are read by the app (a live test on 2026-12-28 found jobs on 14 of 23; Workday's wd3 portals refused with "too many requests" during the test): Workday and SuccessFactors
portals are asked for each of your towns by name, and for the employer's head office when it is within your distance;
jobs outside your distance are left out before their page is opened. Those marked `own career page` have a plain list
page you can add as one of your career pages. Those marked `not readable yet` build their list with JavaScript. To
refresh the list from a new research table, run `python tools/employers_from_research.py <table.csv>`.

For a CSV file or a long list of company boards, copy `config.example.yaml` to `config.yaml` and see `companies.example.yaml`.

</details>

<details>
<summary><b>Coming from version 1</b></summary>
<br>

Version 1 had ten fixed CV families. That dictionary is now `examples/keywords_ten_families.json`. To keep using it, set `keywords_path` to that file in `config.yaml` and pass your searches with `jobfilter run --urls-file urls.txt`. `seen.sqlite` and your Excel lists keep working. The column `distance_from_heilbronn_km` is now `distance_km`, measured from your first town.

</details>

<details>
<summary><b>Development</b></summary>
<br>

`pip install -e ".[dev]"`, then `pytest`. The scoring rules are in `jobfilter/scoring.py`, everything built from a profile in `jobfilter/profile.py`, and the ad reader in `jobfilter/adreader`. Third-party data is listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

</details>
