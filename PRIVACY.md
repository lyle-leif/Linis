# Privacy

Linis has no account, no ads and no usage tracking, and it sends your data to no server. It works on your computer.

## What Linis reads

- File names, sizes and dates in the folders it scans (Downloads, Desktop, Documents, Pictures, Videos by default), and folder sizes across the system drive when you ask where your space went.
- File contents only where a feature needs them: comparing files to find exact duplicates, reading a document when you ask for an explanation, and reading the text in screenshots when you use the Screenshot Analyzer.
- The list of installed apps, running programs, and a few Windows settings (for example whether hibernation is on).

## What Linis stores

Everything is in `%USERPROFILE%\.linis` on your computer:

- the scan results, your ticks and settings, and the cleanup history used by Undo;
- saved reports (apps, storage, Temp files, developer caches), which include file and folder paths;
- `audit.log`, a record of what Linis did, including paths and what the assistant looked up;
- for the Screenshot Analyzer: the text read from your screenshots, captions, tags and small thumbnails. This can be private. `linis screens forget` erases it.
- in `icons`: small copies of the icons of your apps and folders, read from Windows on your computer so the window can show them. Nothing is downloaded. You can delete this folder at any time.

Uninstalling Linis leaves this folder. Delete it yourself to remove all of it.

## The AI features

The assistant and the Screenshot Analyzer are optional and use [Ollama](https://ollama.com/download), a separate program you install, running on your computer. Linis refuses any Ollama address that isn't this computer. Ollama downloads models from the internet when you ask it to; its own privacy terms apply.

## Other programs

Linis can start other programs for you, such as an app's uninstaller, `npm` or `pip` to clear their caches, or Windows' own tools. What they do is covered by their own terms. The desktop window is drawn by Microsoft Edge WebView2, a Windows component with its own privacy terms.
