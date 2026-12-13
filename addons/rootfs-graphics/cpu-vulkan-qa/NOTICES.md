# Source notices

The project [license](../../../LICENSE) remains applicable to the project distribution. The new standalone C test programs carry MIT notices. The decode-mode shader, synthetic test blocks and reference colors are from the project's earlier CPU ASTC test corpus. The vectors retain the original independent Arm astcenc-derived reference values, including the corrected binary32 UNORM8 reference data. Neither an encoder nor a reference decoder is linked into the probes.

The two review patches modify Mesa 25.2.8 Lavapipe. Keep the upstream notices in the four source files and the complete dependency and license set under `base-notices/` in the corresponding-source archive. The following notice applies to the modified Mesa files.

~~~text
Copyright © 2019 Red Hat.

Permission is hereby granted, free of charge, to any person obtaining a
copy of this software and associated documentation files (the "Software"),
to deal in the Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, sublicense,
and/or sell copies of the Software, and to permit persons to whom the
Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice (including the next
paragraph) shall be included in all copies or substantial portions of the
Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.  IN NO EVENT SHALL
THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS
IN THE SOFTWARE.
~~~
