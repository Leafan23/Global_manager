"""KOMPAS-3D export adapted from Leafan23/dxf_creator_for_kompas, API.py.

Copyright (c) 2026 Leafan

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

from contextlib import contextmanager
from math import hypot
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory, gettempdir
from threading import Lock
from uuid import uuid4

import integrations.kompas.api as kapi


_DRAWING = 1
_PART = 4
_MODEL_FACES = 6
_EXPORT_LOCK = Lock()


def export_dxf(source: Path, destination: Path, *, scope) -> Path:
    """Export the saved execution of one part using its largest planar face."""
    return _export(source, destination, (".m3d",), ".dxf", _export_dxf, scope)


def export_pdf(source: Path, destination: Path, *, scope) -> Path:
    """Export one KOMPAS drawing or specification to PDF."""
    return _export(source, destination, (".cdw", ".spw"), ".pdf", _export_pdf, scope)


def _export(source, destination, input_suffixes, output_suffix, convert, scope) -> Path:
    source = Path(source).resolve(strict=True)
    if not source.is_file() or source.suffix.lower() not in input_suffixes:
        raise ValueError(f"Недопустимый формат исходного файла: «{source.name}».")
    destination = scope.require(destination)
    if destination.suffix.lower() != output_suffix:
        raise ValueError(f"Укажите файл с расширением {output_suffix}.")

    with TemporaryDirectory(prefix="kompas-export-", dir=destination.parent) as work:
        temporary_output = Path(work) / f"export{output_suffix}"
        with _EXPORT_LOCK, _connected_application() as application:
            convert(application, source, temporary_output)
        if not temporary_output.is_file() or not temporary_output.stat().st_size:
            raise RuntimeError(f"КОМПАС‑3D не создал файл «{destination.name}».")
        temporary_output.replace(scope.require(destination))
    return destination


def _connected_application():
    return kapi.quiet_application("Откройте КОМПАС‑3D и повторите экспорт.")


def _export_pdf(application, source: Path, output: Path):
    library = Path(application.SystemSettings.SystemPath(5)) / "Pdf2d.dll"
    _convert(application, library, source, output)


def _export_dxf(application, source: Path, output: Path):
    api = kapi.api7_module()
    with _temporary_kompas_file(".m3d") as work_model:
        copyfile(source, work_model)
        model = kapi.open_document(application.Documents, work_model, read_only=False,
                                    error=f"КОМПАС‑3D не открыл «{source.name}».")

        try:
            if model.DocumentType != _PART:
                raise ValueError(f"Документ «{source.name}» не является деталью.")
            part = api.IKompasDocument3D(model).TopPart
            face = _largest_planar_face(api, part)
            if face is None:
                raise ValueError(f"В детали «{source.name}» нет плоской грани для DXF.")
            matrix = _face_projection_matrix(face)
            unfold = _prepare_flat_pattern(api, part, face)
            projections = api.IKompasDocument3D1(model).ViewProjectionManager
            projection = projections.Add()
            projection.Name = "DXF-" + uuid4().hex
            if not projection.SetMatrix3D(matrix) or not projection.Update():
                raise RuntimeError("КОМПАС‑3D не сохранил ориентацию для DXF.")

            _convert_flat_view(application, api, model, projection.Name, unfold, output)
        finally:
            kapi.close_document(model)


@contextmanager
def _temporary_kompas_file(suffix: str):
    # KOMPAS can hold the folder of an opened file as its working directory.
    path = Path(gettempdir()) / f"kompas-export-{uuid4().hex}{suffix}"
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


def _largest_planar_face(api, part):
    objects = api.IFeature7(part).ModelObjects(_MODEL_FACES)
    if objects is None:
        return None
    if not isinstance(objects, (tuple, list)):
        objects = (objects,)
    faces = (api.IFace(item) for item in objects)
    return max((face for face in faces if face.IsPlanar), key=lambda face: face.GetArea(1), default=None)


def _face_projection_matrix(face):
    import pythoncom
    from win32com.client import VARIANT

    success, *normal = face.GetNormal(0, 0)
    if not success or not (length := hypot(*normal)):
        raise RuntimeError("КОМПАС‑3D не определил нормаль к плоской грани.")
    zx, zy, zz = (value / length for value in normal)
    # Pick a stable tangent by projecting a basis axis onto the face.
    if abs(zx) < 0.9:
        tangent = (1 - zx * zx, -zx * zy, -zx * zz)
    else:
        tangent = (-zy * zx, 1 - zy * zy, -zy * zz)
    length = hypot(*tangent)
    xx, xy, xz = (value / length for value in tangent)
    yx, yy, yz = zy * xz - zz * xy, zz * xx - zx * xz, zx * xy - zy * xx
    return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, (
        xx, xy, xz, 0.0,
        yx, yy, yz, 0.0,
        zx, zy, zz, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ))


def _prepare_flat_pattern(api, part, face) -> bool:
    sheet_metal = api.ISheetMetalContainer(part)
    if not (sheet_metal.SheetMetalBodies.Count or sheet_metal.ConvertsToSheetMetals.Count):
        return False

    parameters = sheet_metal.SheetMetalBendUnfoldParameters
    if parameters.IsCreated:
        parameters.FixedFaces = None
        parameters.UpdateParam()
    parameters.FixedFaces = face
    if not parameters.UpdateParam():
        raise RuntimeError("КОМПАС‑3D не построил развёртку листовой детали.")
    return True


def _convert_flat_view(application, api, model, projection_name: str, unfold: bool, output: Path):
    with _temporary_kompas_file(".cdw") as drawing_path:
        drawing = application.Documents.Add(_DRAWING, False)
        if drawing is None:
            raise RuntimeError("КОМПАС‑3D не создал промежуточный чертёж.")

        try:
            drawing_2d = api.IKompasDocument2D(drawing)
            views = drawing_2d.ViewsAndLayersManager.Views
            if not views.AddStandartViews(model.PathName, projection_name, 0, 0, 0, 1, 0, 0):
                raise RuntimeError("КОМПАС‑3D не создал вид детали на чертеже.")
            view = api.IAssociationView(views.View(1))
            view.Unfold = unfold
            part = api.IKompasDocument3D(model).TopPart
            marking = api.IEmbodimentsManager(part).GetCurrentEmbodimentMarking(-1, False)
            if marking:
                api.IEmbodimentsManager(view).SetCurrentEmbodiment(marking)
            if not view.Update() or not kapi.rebuild(api.IKompasDocument2D1(drawing)):
                raise RuntimeError("КОМПАС‑3D не перестроил вид детали.")
            drawing.LayoutSheets.ItemByNumber(1).Delete()

            drawing.SaveAs(str(drawing_path))
            if not drawing_path.is_file():
                raise RuntimeError("КОМПАС‑3D не сохранил промежуточный чертёж.")
            library = Path(application.SystemSettings.SystemPath(1)) / "ImpExp" / "dwgdxfExp.rtw"
            _convert(application, library, drawing_path, output)
        finally:
            kapi.close_document(drawing)


def _convert(application, library: Path, source: Path, output: Path):
    converter = application.Converter(str(library))
    if converter is None:
        raise RuntimeError(f"Не удалось загрузить конвертер КОМПАС‑3D «{library.name}».")
    if not converter.Convert(str(source), str(output), 1, False):
        raise RuntimeError(f"КОМПАС‑3D не экспортировал «{source.name}» в {output.suffix.upper()}.")
