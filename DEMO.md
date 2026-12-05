# Run the demo page on your own computer

This guide is for the next version of the checker. The released v1.0.0 does not have the demo command yet.

**Who this is for:** a teammate who has never seen the checker.
**What you will have at the end:** a web page on your own computer that checks medicines for interactions.

An interaction is a pair of medicines that can cause harm when taken together.

The demo is for showing and testing only.
Do not use it to treat a patient.
[KNOWN-ISSUES.md](KNOWN-ISSUES.md) lists the faults in the checker and its table: some lines are not checked, and some real interactions are missed or graded too low. Read it before you trust an answer.
Do not type a patient's name or any patient number into the page.

## 1. What you need

| Item | What |
|---|---|
| Python | Version 3.10 or newer. Python is the program that runs the checker. The container way does not need it on your computer. |
| Git | Git is a program that copies code. You use it to get a copy of this version. |
| Docker | Only for the container way. Docker runs a program in a sealed box called a container. |
| Disk space | About 200 MB free. The table is the one file that holds all the interaction knowledge. It is 56 MB (59.1 million bytes). |
| Memory | About 1 GB free. |
| Internet | Once, to get the code and the table (and, for ways B and C, build parts). The demo checks without internet. |
| Browser | Any current web browser. If you have no browser on this computer, open the address from another app or skip the tour. |

Check your Python version.

macOS (not yet run on macOS) and Linux:

```bash
python3 --version
```

Tested on: Linux, including an Ubuntu 24.04 container.

Windows PowerShell (not yet tested on Windows):

```powershell
py --version
```

Tested on: not tested.

You should see `Python 3.10` or a higher number.

How far to trust the commands:

- Each command block has a **Tested on** line. It says where that command was tried before this page was written. It is not an instruction to you.
- "Linux" means a Linux test machine, with a local copy of the code.
- "Ubuntu 24.04 containers" means a clean, throwaway Linux system, also with a local copy of the code.
- macOS: not yet run on macOS.
- Windows: not yet tested on Windows.
- The table download from GitHub has been run on Linux, including in all three ways, with the earlier table v1.0.5. It has not been run with table v1.1.4b, or on macOS or Windows.
- This version of the code is not on GitHub yet. Every test used a copy made on the test machine.

## 2. Start the demo

All three ways start the same page.
**Way A is the shortest. Use it if you are unsure.**

First get the code. Every way needs this.

Get a copy of this version of the code (for example with `git clone`), then go into its folder.
A git clone is a copy of the code that you make with Git.
This guide calls that folder `even-ddi`.

macOS, Linux and Windows PowerShell:

```bash
cd even-ddi
```

Tested on: Linux. Not yet run on macOS. Not yet tested on Windows.

The address `https://github.com/vinaybhardwaj-commits/even-ddi.git` gives the released v1.0.0. That copy cannot run the demo.

The first start downloads the table, 56 MB (59.1 million bytes), and checks it.
Later starts use the saved copy.
The download from GitHub has been run on Linux with the earlier table v1.0.5, not yet with v1.1.4b.

The download needs to reach `github.com` and `release-assets.githubusercontent.com`.
If you have a firewall, allow both. A firewall blocks network addresses.
If you need a proxy (a go-between server for internet traffic), set the setting `https_proxy`. The demo uses it.

The table comes from the GitHub release tagged `table-ddi-table-v1.1.4b-2933a696`.
A release is a download page on GitHub. A tag is its name.
The two files are:

```text
https://github.com/vinaybhardwaj-commits/even-ddi/releases/download/table-ddi-table-v1.1.4b-2933a696/ddi-table-v1.1.4b-2933a696.ddipack.sha256
https://github.com/vinaybhardwaj-commits/even-ddi/releases/download/table-ddi-table-v1.1.4b-2933a696/ddi-table-v1.1.4b-2933a696.ddipack
```

### Way A: from the git clone

**Folder:** run these in the clone folder `even-ddi`. `cd even-ddi` puts you there.

macOS and Linux:

```bash
python3 -m ddi_checker.demo
```

Tested on: Ubuntu 24.04 containers and a Linux test machine, including the first download of the table from GitHub. Not yet run on macOS.

Windows PowerShell:

```powershell
py -m ddi_checker.demo
```

Tested on: not tested. Not yet tested on Windows.

### Way B: installed library

**Folder:** run these in the clone folder `even-ddi`. `cd even-ddi` puts you there.

A library is the checker installed into Python with `pip`, the Python installer.
A virtual environment is a private folder for that install.
`pip` needs internet once to fetch its build tool, `setuptools`.
With no internet, `pip install .` stops with `No matching distribution found for setuptools>=61`. Use Way A instead.
If you added the option `--no-build-isolation`, the message is `Cannot import 'setuptools.build_meta'`. Use Way A instead.

macOS and Linux:

```bash
python3 -m venv ddi-venv
. ddi-venv/bin/activate
pip install .
ddi-demo
```

Tested on: all four lines ran on a Linux test machine that had the `python3-venv` package. On Ubuntu 24.04 containers without that package the lines failed; there the install and `ddi-demo` worked only with a different way of making the virtual environment. Not yet run on macOS.

If the first line fails on Ubuntu, stop there. The system package `python3-venv` is missing. See `ensurepip is not available` in Troubleshooting, or use Way A.

Windows PowerShell:

```powershell
py -m venv ddi-venv
ddi-venv\Scripts\python -m pip install .
ddi-venv\Scripts\ddi-demo
```

Tested on: not tested. Not yet tested on Windows.

### Way C: container

**Folder:** run these in the clone folder `even-ddi`. `cd even-ddi` puts you there.

The first build downloads the Python base image `python:3.12-slim`, about 50 MB. It needs internet.
A base image is a ready-made starting box.
On Linux, if Docker says `permission denied`, put `sudo` in front, or ask your administrator to add you to the `docker` group (the users allowed to run Docker).

macOS, Linux and Windows PowerShell:

```bash
docker build -f deploy/Dockerfile.demo -t ddi-demo .
docker run --rm -p 127.0.0.1:8788:8788 -v ddi-table:/var/cache/ddi ddi-demo
```

Tested on: Linux, with Ubuntu 24.04 containers. The first line was run only with a local Ubuntu base image, chosen with `--build-arg BASE=...`. The build line exactly as written, with `python:3.12-slim`, has not been run. The second line ran as written, including the table download from GitHub. Not yet run on macOS. Not yet tested on Windows.

Keep `127.0.0.1:` in the second line.
It means only your computer can open the page.
The page has no login.

If port 8788 is busy, use another number on the left. A port is a numbered door on your computer.

```bash
docker run --rm -p 127.0.0.1:8790:8788 -v ddi-table:/var/cache/ddi ddi-demo
```

Tested on: Linux, with the image built from the local Ubuntu base image. Not yet run on macOS or Windows.

Then open `http://localhost:8790`. The container still prints 8788.

### Where the table copy is kept

The demo saves the table in a folder called the cache folder.
The terminal prints the exact place on the line that starts `Table file:`.

| System | Folder |
|---|---|
| Linux | If the setting `XDG_CACHE_HOME` is set and not empty: `$XDG_CACHE_HOME/ddi-checker`. Otherwise: `~/.cache/ddi-checker` (`~` means your home folder). |
| macOS | `~/Library/Caches/ddi-checker` |
| Windows | `%LOCALAPPDATA%\ddi-checker`. If `LOCALAPPDATA` is not set: `AppData\Local\ddi-checker` in your home folder. |
| Container | A Docker volume (a storage space Docker manages) named `ddi-table`. |

A setting here means an environment variable: a named value your terminal passes to programs.
The setting `DDI_CACHE_DIR` replaces the Linux, macOS and Windows folders above.
The option `--cache-dir` replaces them all.
The delete commands below use the usual folders. If your `Table file:` line shows another folder, delete the two files there.

To delete the copy, stop the demo first. The next start downloads it again.

Linux:

```bash
rm ~/.cache/ddi-checker/ddi-table-v1.1.4b-2933a696.ddipack ~/.cache/ddi-checker/ddi-table-v1.1.4b-2933a696.ddipack.sha256
```

Tested on: Linux.

macOS:

```bash
rm ~/Library/Caches/ddi-checker/ddi-table-v1.1.4b-2933a696.ddipack ~/Library/Caches/ddi-checker/ddi-table-v1.1.4b-2933a696.ddipack.sha256
```

Tested on: not tested. Not yet run on macOS.

Windows PowerShell:

```powershell
Remove-Item "$env:LOCALAPPDATA\ddi-checker\ddi-table-v1.1.4b-2933a696.ddipack", "$env:LOCALAPPDATA\ddi-checker\ddi-table-v1.1.4b-2933a696.ddipack.sha256"
```

Tested on: not tested. Not yet tested on Windows.

Container:

```bash
docker volume rm ddi-table
```

Tested on: not tested.

## 3. What you should see

The terminal is the window where you typed the command.
`<cache folder>` below stands for the folder in "Where the table copy is kept". The terminal prints it in full.

On the first start you see:

```text
The table is not on this computer yet. Downloading it once (about 59 MB).
Downloading https://github.com/vinaybhardwaj-commits/even-ddi/releases/download/table-ddi-table-v1.1.4b-2933a696/ddi-table-v1.1.4b-2933a696.ddipack.sha256
  to <cache folder>/ddi-table-v1.1.4b-2933a696.ddipack.sha256
Downloading https://github.com/vinaybhardwaj-commits/even-ddi/releases/download/table-ddi-table-v1.1.4b-2933a696/ddi-table-v1.1.4b-2933a696.ddipack
  to <cache folder>/ddi-table-v1.1.4b-2933a696.ddipack
  25% of 56 MB
  50% of 56 MB
  75% of 56 MB
  100% of 56 MB
Table file: <cache folder>/ddi-table-v1.1.4b-2933a696.ddipack (downloaded just now)
Checking and loading the table. This can take a minute.

Demo page: http://localhost:8788
Table: ddi-table-v1.1.4b-2933a696
Press Ctrl+C to stop.
```

The launcher prints "about 59 MB" and then "of 56 MB". Both mean the same file of 59.1 million bytes.

On later starts you see:

```text
Table file: <cache folder>/ddi-table-v1.1.4b-2933a696.ddipack (cache folder)
Checking and loading the table. This can take a minute.

Demo page: http://localhost:8788
Table: ddi-table-v1.1.4b-2933a696
Press Ctrl+C to stop.
```

If port 8788 is busy, you see this instead (this example is a later start):

```text
Table file: <cache folder>/ddi-table-v1.1.4b-2933a696.ddipack (cache folder)
Checking and loading the table. This can take a minute.
Port 8788 is in use, so the page uses port 8789.

Demo page: http://localhost:8789
Table: ddi-table-v1.1.4b-2933a696
Press Ctrl+C to stop.
```

Open the address it prints. The number can be higher than 8789.

- Open the printed address in your browser. `localhost` means "this computer".
- The page heading says **Drug interaction check**, with a small **demo** label. The browser tab says **Interaction check demo**.
- The line at the bottom (the footer) reads `Table: ddi-table-v1.1.4b-2933a696 · Engine: 1.0.1 · Service: ddi-api-1.0.1`, then the time taken.
- You do not need to make a key or a settings file.

## 4. Guided tour

The tour needs a browser.
If you have no browser on this computer, open the address from another app or skip the tour.

### 4.1 Alert levels

| Level | What you see | What it means |
|---|---|---|
| **Contraindicated** | A red box. **Continue** stays off until you type a reason. | These two medicines should not be given together. |
| **Major** | A pop-up. You must click **I have read this**. | A serious interaction. A person must read it. |
| **Moderate** | A box on the page. It does not interrupt. | Worth knowing. |
| **Minor** | Hidden. Click **show minor (information)**. | Small effect. For information. |
| **Could not check** | A box headed **Notice: could not check**, with the line named. | That line, or part of it, was not compared. **No alert does not mean safe.** |

### 4.2 The two tabs

The two tab buttons are at the top right. Switching tabs clears the results.

| Click | What appears |
|---|---|
| **Prescription** | One list of medicines. Every medicine is compared with every other. |
| **Inpatient** | One new order, and a list of orders the patient is already on. Only alerts that involve the new order are shown. |

### 4.3 Check your own medicines

Example lines have an amber bar on the left.
After an example, picking from the formulary, **+ Add line** or pressing Enter starts a new, empty list.

1. Click the **Prescription** tab.
2. Click **Clear**.
3. Type `Tab Warfarin 5mg` in the first line.
4. Press Enter. A new line appears.
5. Type `Tab Aspirin 75mg`.
6. Click **Check**.
7. A **major** pop-up appears.
8. Click **I have read this**.

| Control | What it does |
|---|---|
| **Search the formulary** | A formulary is a hospital's list of medicines. Type at least two letters. Click a result (or press Enter on it) to add it as a line. |
| The medicine box | Type any medicine. Pasting several lines makes several lines. |
| **+ Add line** | Adds an empty line. |
| **route: not set** | The route is how the medicine is given, for example by mouth (`oral`) or on the skin (`topical`). Set it only if you know it. |
| **×** | Removes that line. The last line is only emptied. |
| **Check** | Checks the lines. |
| **Clear** | Empties the list and the results. |
| **+ Add active order** (Inpatient tab) | Adds a line to the list of current orders. |
| **Check new order** (Inpatient tab) | Checks the new order against the current orders. |
| **Clear** (Inpatient tab) | Empties the new order, the current orders and the results. |
| **Start a new prescription** | Appears after an example (not after the Inpatient one). Empties the lines and results. |
| **Continue** (under the results) | Imitates sending the prescription. It shows "Reason recorded (demo: nothing is stored). Continuing." |
| The reason box (red results only) | Type a reason in every red box to switch **Continue** on. Nothing is saved. |

### 4.4 The twelve examples

Click a button under **One-click examples**.
The lines fill in and the check runs.
A short description appears under the buttons.

| Example | What you see | What it means |
|---|---|---|
| 1. Contraindicated pair (simvastatin, clarithromycin) | Red box. **Continue** is off. | Do not give together. |
| 2. Major interaction (warfarin, aspirin) | Pop-up. | Read before you continue. |
| 3. Moderate interaction (pantoprazole, clopidogrel) | A moderate notice. | Worth knowing. |
| 4. Duplicate ingredient | A duplicate-therapy warning for paracetamol (the page calls it acetaminophen). Serratiopeptidase is listed as having no interaction data. | The same drug is on two lines. |
| 5. Skin gel | Two results. With route **topical**, the pair is set aside. With no route, a **major** alert stays. | A skin product is ignored only when the checker is sure it is used on the skin. |
| 6. Misspelt name | "Not checked: Tab Clopidogril 75mg". | The checker does not guess spellings. |
| 7. Supplement interaction (levothyroxine, iron) | A moderate notice. | Supplements can interact too. |
| 8. Could not check | One name is not recognised. Fish oil has no interaction data. | These lines were not checked. |
| 9. Inpatient: new order against active orders | The **Inpatient** tab opens. A **major** alert for aspirin with warfarin. Two minor items are hidden. | Only alerts about the new order are shown. |
| 10. Three drugs, two alerts | One **major** and one **moderate**. | One prescription can raise several alerts. |
| 11. Combination brand | Two moderate notices. | Every ingredient of the brand is read and checked. |
| 12. Combination with an unchecked part | A **major** alert, and "Part of a line not checked: mineral". | A combination was only partly checked. |

The **Notice: could not check** box appears only when something was not checked.
When every line was recognised you see a green line: "Every line was recognised and has interaction data."
With one medicine only, the page says: "Add a second medicine: an interaction needs two".
With no alert, it says: "No alerts for the lines that could be checked."

To see a **minor** item:

1. Click **Clear**.
2. Type `Tab Mercaptopurine 50mg`, press Enter, type `Tab Ciprofloxacin 500mg`.
3. Click **Check**.
4. Click **show minor (information)**.

### 4.5 Version 2 preview

Version 2 adds notes under the normal result.
It never changes or lowers a normal alert.
All of it works offline: it uses no AI model and no outside service.

| Control | What it does |
|---|---|
| **show v2 advice (preview)** | A switch. It is off when the page opens. On, a v2 box appears under each result. Off, the box goes. |
| **Patient context (optional, used only for the v2 preview)** | Click to open. |
| **Age (years)**, **QTc (ms)** | Whole numbers. QTc is a heart-rhythm measurement. |
| **eGFR (mL/min)**, **Potassium (mmol/L)** | eGFR is a blood test of kidney function. Potassium is a blood salt. |
| **Pregnant**, **Bleeding risk** | These boxes change nothing yet. No rule uses them. |

**The patient boxes are not emptied by Clear or Start a new prescription.**
Empty them by hand before you check another patient.
The v2 switch also stays on until you untick it.

Four kinds of note can appear:

| Note | Meaning |
|---|---|
| **draft rule** | A named pair, often needing patient details. |
| **combination** | Several medicines whose risk adds up. |
| **no table entry** | Two recognised medicines with nothing in the table. That does not show the pair is without risk. |
| **not enough data** | The table cannot grade the pair. That does not show the pair is without risk. |

A note with no grade is labelled NOTE.
The box always says: "The label-reading model is not available in this demo, so no drug label was read."
It also says: "These notes come from draft rules and drug-class tags that no clinician has signed, and from gaps in the table."
Do not act on them.

#### The six Version 2 examples

Click a button under **Version 2 examples**.
It fills the medicines and patient boxes, ticks the switch, runs the check and scrolls to the v2 box.
If a pop-up appears, click **I have read this**.
All six work offline. None needs the label-reading model.

| Button | Normal result | What the v2 box adds |
|---|---|---|
| Salbutamol with warfarin: no table entry | No alert. | A **no table entry** note. |
| Thyroxine with iron: no table entry | No alert. Ferrous ascorbate is listed as could not check. A pair is set aside for lack of data. | One **no table entry** note and one **not enough data** note. |
| Azithromycin with formoterol: low potassium, long QT | Moderate. | A **major draft rule** note: correct potassium and magnesium and check the heart tracing. |
| Etoricoxib with telmisartan: poor kidney function | Moderate. | A **major draft rule** note: risk of kidney injury. |
| Tramadol, clonazepam, pregabalin: sedation adds up | Pop-up. Two major, one moderate. | A **major combination** note: sleepiness and slow breathing add up. |
| Rivaroxaban, clopidogrel, diclofenac: bleeding adds up | Pop-up. Two major, one moderate. | A **major combination** note: bleeding risk adds up. |

The line "Expected from v2" above the result differs from the box in two cases:

- Thyroxine with iron: it says two pairs have no data. The box shows one pair with no entry and one with not enough data.
- Etoricoxib with telmisartan: it ends "use paracetamol". The box ends with advice to check blood tests in 3 days.

When the advisor finds nothing, the box says which three things it looks for, and that it found none.
If the box says "v2 preview unavailable. The v1 result above is unchanged.", only the normal result is valid.

## 5. Stop the demo

1. Go to the terminal where the demo is running.
2. Press **Ctrl** and **C** together. On macOS use the **Control** key, not Command.
3. Wait for the word `Stopped.`
4. Close the browser tab.

Ctrl+C sends the stop signal; if the demo runs in the background, stop it with `kill -INT <pid>` (`<pid>` is the demo's process number; Linux and macOS, not yet tested on Windows).

In the container way, Ctrl+C also stops it.

## 6. Troubleshooting

A checksum is a fingerprint of a file.

| What you see | What it means | What to do |
|---|---|---|
| `Port 8788 is in use, so the page uses port 8789.` | Another program has port 8788. | Open the printed address. |
| `No free port between ... so the page cannot start` | Many ports are busy. | Start again and add `--port` with another number. |
| `The table ... does not match the released checksum, so the demo will not start` | The table file is damaged or is not the released one. | Delete that file and its `.sha256` file (see "Where the table copy is kept"). Run the command again. |
| `The downloaded table does not match the released checksum, so nothing was kept` | The download was damaged. | Run the command again. If it repeats, report it. |
| `The checksum file ... .sha256 is missing` | The second file is not beside the table. | Download the `.sha256` file from the release tagged `table-ddi-table-v1.1.4b-2933a696`. Put it next to the table. |
| `This demo needs Python 3.10 or newer`, or `pip` refuses your Python | Your Python is too old. | Install it from <https://www.python.org/downloads/>. Open a new terminal. |
| `python3: command not found` | Python is not installed. | Install it as above. |
| `The virtual environment was not created successfully because ensurepip is not available` | The `python3-venv` package is missing. | Install it (command below), then run the Way B lines again. Or use Way A. |
| `error: externally-managed-environment` | `pip` ran outside the virtual environment, because the `venv` step failed. | Same remedy: install `python3-venv` (below) and start Way B again, or use Way A. |
| `ddi-demo: command not found` | The virtual environment is not active, or was never made. | Run `. ddi-venv/bin/activate` again. If that file does not exist, see the `ensurepip` row. |
| `port is already allocated` (container way) | Another program, or another copy of the demo, has port 8788. | Use the line with `127.0.0.1:8790:8788` in Way C. Then open `http://localhost:8790`. |
| `The download failed: ...` | No internet, or GitHub could not be reached. | Connect and run the command again. Or use your own copy of the table (below). |
| `The download failed` with a certificate error, on macOS | Python cannot check the web site's identity yet. | Run the **Install Certificates** command that came with Python. |
| `The folder ... cannot be written` | The demo cannot save the table there. | Add `--cache-dir` with a folder you can write to. |
| `The demo could not start (...)` | Something else failed. | Check free disk space and memory. Report the line. |
| A red bar: **BLOCKED: interaction check unavailable** | The checker did not answer. Nothing was checked. | Check the terminal. If the demo stopped, start it again. Reload the page. |
| A box: **Notice: could not check**, naming a line | The line was not recognised, or the table has no data for it. This is not a fault. | Write the full medicine name. A pharmacist must check what stays unchecked. |
| `request not valid: ...` on the page | The page could not send those lines. | Click **Clear** and type them again. |
| The browser cannot connect | The demo is not running, or the address is wrong. | Keep the terminal open. Copy the printed address. |

### Install the missing `python3-venv` package

Ubuntu (needs administrator rights):

```bash
sudo apt install python3-venv
```

If the error message names another package, such as `python3.12-venv`, install that one.

Tested on: not tested.

### Use your own copy of the table (no internet)

You need two files side by side: `ddi-table-v1.1.4b-2933a696.ddipack` and `ddi-table-v1.1.4b-2933a696.ddipack.sha256`.
Replace `/path/to` with their folder.

**Folder:** run these in the clone folder `even-ddi`. `cd even-ddi` puts you there.

macOS (not yet run on macOS) and Linux:

```bash
python3 -m ddi_checker.demo --table /path/to/ddi-table-v1.1.4b-2933a696.ddipack
```

Tested on: Linux, including an Ubuntu 24.04 container. Not yet run on macOS.

Windows PowerShell (not yet tested on Windows):

```powershell
py -m ddi_checker.demo --table C:\path\to\ddi-table-v1.1.4b-2933a696.ddipack
```

Tested on: not tested. Not yet tested on Windows.

More about the checker: [README.md](README.md).
