# FinTS runtime notices

palaia-finance's Python server and Java bridge are MIT-licensed. The separately
linked **hbci4java 4.1.17** library is Copyright Stefan Palme, Olaf Willuhn,
Janning Vygen and its other contributors; licensed under **LGPL 2.1 or later**.
The full LGPL text is in [COPYING.LIB](COPYING.LIB).

Upstream: https://github.com/hbci4j/hbci4java

Corresponding source (the precise published version):
https://repo.maven.apache.org/maven2/com/github/hbci4j/hbci4j-core/4.1.17/hbci4j-core-4.1.17-sources.jar

Our modifications to the library are the reproducible filtering operation in
[prepare.py](prepare.py): remove executable jobs other than the listed reads
and app authentication, all outgoing non-allowlisted HK segments, payment XML
generators and PAIN schemas/classes, examples and obsolete protocol syntaxes.
No library source method is modified. Incoming bank parameter definitions can
still describe services the bank offers; they do not enable sending them.
The resulting library is `/opt/palaia-bank/lib/hbci4j-readonly.jar` in the image;
the original unrestricted jar is never shipped. The bridge class files remain
separate in `/opt/palaia-bank/classes`. Source and build instructions accompany
every version of this repository, including `dependencies.json` (artifact
URLs and SHA-256 digests). No library code is statically linked into the bridge.

You may replace the library with your own compatible build, for example by
building an image with your modified checksummed artifact and the same filter,
or mounting a compatible jar at that path. The filtering is a safety property
of the distributed image; replacing the jar changes that property. Reverse
engineering for debugging modifications to the LGPL library is permitted.

The runtime also links Jakarta XML Binding API 4.0.2 (EDL 1.0), Jakarta
Activation API 2.1.3 (EDL 1.0), GlassFish JAXB runtime/core/TXW2 4.0.5 (EDL 1.0),
istack commons runtime 4.1.2 (EDL 1.0) and Angus Activation 2.0.2
(EDL 1.0). Their original license/notice resources stay in their jars;
the complete artifact list is `dependencies.json`. Java is the Debian
OpenJDK 21 runtime (GPLv2 with Classpath Exception); its license files stay
with the installed runtime.
