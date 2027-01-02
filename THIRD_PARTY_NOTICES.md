# SB16remote 2027.01.02 · Windows x64

Лицензия MIT пульта находится в [LICENSE](LICENSE). У сторонних компонентов свои условия. При передаче архива сохраняйте папку [LICENSES](LICENSES) и этот файл.

Inventory of the Windows build from its CArchive (129 entries), embedded PYZ (562 modules), build tables and installed distributions. The [license directory](LICENSES) includes copyright notices and full open-source terms. Whitespace was normalized. Versions below refer to the distributing package where individual files have no version.

## Python packages

Component | Terms | Authors / maintainers | Included files
---|---|---|---
[pyserial 3.5](https://pypi.org/project/pyserial/3.5/) | BSD-3-Clause | Chris Liechti | [pyserial.txt](LICENSES/pyserial.txt)
[pywebview 6.2.1](https://pypi.org/project/pywebview/6.2.1/) | BSD-3-Clause | Roman Sirokov and contributors | [pywebview-LICENSE.txt](LICENSES/pywebview-LICENSE.txt)
[pythonnet 3.2.1](https://pypi.org/project/pythonnet/3.2.1/) | MIT | Python.NET contributors | [pythonnet-AUTHORS.md.txt](LICENSES/pythonnet-AUTHORS.md.txt) [pythonnet-LICENSE.txt](LICENSES/pythonnet-LICENSE.txt)
[clr_loader 0.3.1](https://pypi.org/project/clr_loader/0.3.1/) | MIT | Benedikt Reinartz | [clr_loader-LICENSE.txt](LICENSES/clr_loader-LICENSE.txt)
[bottle 0.13.5](https://pypi.org/project/bottle/0.13.5/) | MIT | Marcel Hellkamp | [bottle-LICENSE.txt](LICENSES/bottle-LICENSE.txt)
[proxy-tools 0.1.0](https://pypi.org/project/proxy-tools/0.1.0/) | BSD-2-Clause* | Armin Ronacher and Jonathan Tushman | [proxylic2.txt](LICENSES/proxylic2.txt)
[cffi 2.1.1](https://pypi.org/project/cffi/2.1.1/) | MIT-0 | Armin Rigo and Maciej Fijalkowski | [cffi-LICENSE.txt](LICENSES/cffi-LICENSE.txt)
[pycparser 3.12](https://pypi.org/project/pycparser/3.12/) | BSD-3-Clause | Eli Bendersky | [pycparser-LICENSE.txt](LICENSES/pycparser-LICENSE.txt)
[typing_extensions 4.16.0](https://pypi.org/project/typing_extensions/4.16.0/) | PSF-2.0 | Python contributors | [typing_extensions-LICENSE.txt](LICENSES/typing_extensions-LICENSE.txt)
[setuptools 84.2.1](https://pypi.org/project/setuptools/84.2.1/) | MIT | PyPA | [setuptools-LICENSE.txt](LICENSES/setuptools-LICENSE.txt)
[packaging 26.4](https://pypi.org/project/packaging/26.4/) | Apache-2.0 OR BSD-2-Clause | Donald Stufft and contributors | [packaging-LICENSE.APACHE.txt](LICENSES/packaging-LICENSE.APACHE.txt) [packaging-LICENSE.BSD.txt](LICENSES/packaging-LICENSE.BSD.txt) [packaging-LICENSE.txt](LICENSES/packaging-LICENSE.txt)
[pyinstaller 6.22.3](https://pypi.org/project/pyinstaller/6.22.3/) | GPL-2.0-or-later+exception | PyInstaller contributors | [pyinstaller-COPYING.txt](LICENSES/pyinstaller-COPYING.txt)
[vendor-backports.tarfile 1.2.0](https://pypi.org/project/backports.tarfile/1.2.0/) | MIT | Jason R. Coombs | [vendor-backports.tarfile-LICENSE.txt](LICENSES/vendor-backports.tarfile-LICENSE.txt)
[vendor-jaraco.context 6.1.0](https://pypi.org/project/jaraco.context/6.1.0/) | MIT | Jason R. Coombs | [vendor-jaraco.context-LICENSE.txt](LICENSES/vendor-jaraco.context-LICENSE.txt)
[vendor-jaraco.functools 4.4.0](https://pypi.org/project/jaraco.functools/4.4.0/) | MIT | Jason R. Coombs | [vendor-jaraco.functools-LICENSE.txt](LICENSES/vendor-jaraco.functools-LICENSE.txt)
[vendor-jaraco.text 4.0.0](https://pypi.org/project/jaraco.text/4.0.0/) | MIT | Jason R. Coombs | [vendor-jaraco.text-LICENSE.txt](LICENSES/vendor-jaraco.text-LICENSE.txt)
[vendor-more-itertools 10.8.0](https://pypi.org/project/more-itertools/10.8.0/) | MIT | Erik Rose | [vendor-more-itertools-LICENSE.txt](LICENSES/vendor-more-itertools-LICENSE.txt)
[vendor-packaging 26.3](https://pypi.org/project/packaging/26.3/) | Apache-2.0 OR BSD-2-Clause | Donald Stufft and contributors | [vendor-packaging-LICENSE.APACHE.txt](LICENSES/vendor-packaging-LICENSE.APACHE.txt) [vendor-packaging-LICENSE.BSD.txt](LICENSES/vendor-packaging-LICENSE.BSD.txt) [vendor-packaging-LICENSE.txt](LICENSES/vendor-packaging-LICENSE.txt)
[vendor-tomli 2.4.0](https://pypi.org/project/tomli/2.4.0/) | MIT | Taneli Hukkinen | [vendor-tomli-LICENSE.txt](LICENSES/vendor-tomli-LICENSE.txt)
[vendor-wheel 0.46.3](https://pypi.org/project/wheel/0.46.3/) | MIT | Daniel Holth | [vendor-wheel-LICENSE.txt](LICENSES/vendor-wheel-LICENSE.txt)

The vendor prefix identifies copies in [setuptools](https://github.com/pypa/setuptools/tree/v84.2.1). Original placeholder copyright lines are preserved. Includes _distutils_hack, Python.Runtime.dll, ClrLoader.dll (x86/amd64, assembly 1.0.0.0) and _cffi_backend.

* Proxy Tools metadata says MIT. The shipped code identifies BSD. We reproduce the [upstream two-clause notice](https://github.com/jtushman/proxy_tools/blob/master/LICENSE.txt). Confirm the discrepancy with upstream before relying on MIT.
* [PyInstaller](https://pyinstaller.org/en/stable/license.html) bootloader and loader use the exception in COPYING. Runtime hooks (inspect, pkgutil, multiprocessing, setuptools, tkinter) use [Apache-2.0](LICENSES/apache.txt). Default window icon comes from PyInstaller. Bootloader [zlib 1.3.2](https://github.com/pyinstaller/pyinstaller/tree/v6.22.3/bootloader/zlib) by Gailly and Adler uses [zlib terms](LICENSES/pi-LICENSE.txt). Build tooling including hooks-contrib 2026.11 and the webview collection hook is excluded from the runtime inventory.

## Python runtime and native dependencies

Versions follow binary metadata, runtime reports and [CPython build inputs](https://github.com/python/cpython/blob/v3.14.8/PCbuild/get_externals.bat). Recipe versions are provenance estimates for unversioned binaries.

Component | License and attribution | Source
---|---|---
CPython 3.14.8 | [PSF and historical notices, Python Software Foundation](LICENSES/CPython.txt) | [upstream](https://github.com/python/cpython/tree/v3.14.8)
OpenSSL 3.5.9 | [Apache-2.0, OpenSSL Project](LICENSES/openssl.txt) | [upstream](https://github.com/openssl/openssl/tree/openssl-3.5.9)
libffi 3.4.4 (recipe) | [MIT, Anthony Green and Red Hat](LICENSES/ffi.txt) | [upstream](https://github.com/libffi/libffi/tree/v3.4.4)
Tcl 9.0.4 | [Tcl terms, Regents and contributors](LICENSES/tcllicense.txt) | [upstream](https://github.com/python/cpython-source-deps/tree/tcl-9.0.4.0)
Tk 9.0.4 | [Tk terms, Regents and contributors](LICENSES/tklicense.txt) | [upstream](https://github.com/python/cpython-source-deps/tree/tk-9.0.4.1)
LibTomMath 1.3.0 (Tcl source history) | [Public domain, LibTomMath contributors](LICENSES/tcltomlic.txt) | [upstream](https://github.com/python/cpython-source-deps/tree/tcl-9.0.4.0/libtommath)
zlib1.dll 1.3.2 | [zlib, Gailly and Adler](LICENSES/zlib.txt) | [upstream](https://github.com/madler/zlib/tree/v1.3.2)
zlib-ng 2.2.4 | [zlib, Gailly, Adler and contributors](LICENSES/zng.txt) | [upstream](https://github.com/zlib-ng/zlib-ng/tree/2.2.4)
Zstandard 1.5.7 | [BSD-3-Clause, Meta](LICENSES/zstd.txt) | [upstream](https://github.com/facebook/zstd/tree/v1.5.7)
Expat 2.8.5 | [MIT, Thai Open Source and contributors](LICENSES/expat.txt) | [upstream](https://github.com/python/cpython/tree/v3.14.8/Modules/expat)
bzip2 1.0.8 | [bzip2 terms, Julian Seward](LICENSES/bz.txt) | [upstream](https://github.com/python/cpython-source-deps/tree/bzip2-1.0.8)
mpdecimal 4.0.0 | [BSD-2-Clause, Stefan Krah](LICENSES/mp.txt) | [upstream](https://github.com/python/cpython-source-deps/tree/mpdecimal-4.0.0)
liblzma 5.2.5 | [Public domain library, XZ contributors](LICENSES/xz.txt) | [upstream](https://github.com/python/cpython-source-deps/tree/xz-5.2.5)
Unicode data 16.0.0 | [Unicode License V3, Unicode Inc.](LICENSES/ucd.txt) | [upstream](https://unicode.org/license.txt)

## Web assets

* [Microsoft.Web.WebView2 SDK 1.0.3856.49](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3856.49), Microsoft Corporation. Core, WinForms and loaders for x86/x64/arm64 match NuGet. [BSD-3-Clause](LICENSES/WebView2-LICENSE.txt) and [notices](LICENSES/WebView2-NOTICE.txt). The WebView2 Runtime is installed separately.
* pywebview ships its JS, WebBrowserInterop x86/x64 and pywebview-android.jar. No separate version or independent grant was identified for the interop helpers. No separate third-party font or icon pack was found in the application UI.
* [domJSON 0.1.2](https://github.com/azaslavsky/domJSON), © 2013 Alex Zaslavsky, [MIT](LICENSES/dom2.txt) (upstream notice dated 2014).
* [Native Promise Only 0.8.1](https://www.npmjs.com/package/native-promise-only/v/0.8.1), Kyle Simpson, [MIT](LICENSES/Native-Promise-Only.txt) per embedded header with standard MIT terms. [Symbol-ES6 0.1.2](https://www.npmjs.com/package/symbol-es6/v/0.1.2), © 2017–2018 Rousan Ali, [MIT](LICENSES/symbol-es6.txt). The IE compatibility snippets for EventTarget, CustomEvent and Array.isArray in polyfill.js have no separate version or clear standalone terms in the file.

## Microsoft runtime redistribution review

Microsoft Corporation retains rights in these proprietary Windows components. Verify redistribution rights before public distribution. Authenticode confirms origin only.

* VCRUNTIME140.dll and VCRUNTIME140_1.dll 14.51.36247.0 came from the Python installation. Check the [redistributable list](https://learn.microsoft.com/en-us/visualstudio/releases/2026/redistribution) and [applicable license](https://visualstudio.microsoft.com/license-terms/vs2026-ga-visualcpp-v14-redist-runtime/).
* ucrtbase.dll and 43 api-ms-win forwarders 10.0.26100.4654 came from a libheif tools directory on PATH. The SDK redistributable provenance and the distributor's entitlement remain unconfirmed. See [Universal CRT deployment](https://learn.microsoft.com/en-us/cpp/windows/universal-crt-deployment?view=msvc-170). No libheif library was identified in the archive.
