Spreadsheets as typed tables
============================

Guide: :doc:`/workbook`. The functions, the limits and the errors are importable from ``doc2mark``; the
classes of the result from ``doc2mark.workbook``.

.. autofunction:: doc2mark.read_workbook

.. autofunction:: doc2mark.render_for_model

.. autodata:: doc2mark.WORKBOOK_SCHEMA_VERSION

.. autoclass:: doc2mark.WorkbookLimits

.. autoclass:: doc2mark.Workbook
   :members: close

.. autoclass:: doc2mark.workbook.Sheet

.. autoclass:: doc2mark.workbook.Table
   :members: iter_rows

.. autoclass:: doc2mark.workbook.Column

.. autoclass:: doc2mark.workbook.Row
   :members: to_dict

.. autoclass:: doc2mark.workbook.TitleRow

.. autoclass:: doc2mark.workbook.UncachedFormula

.. autoclass:: doc2mark.workbook.CellError

.. autoclass:: doc2mark.workbook.SheetImage
   :members: read

.. autoclass:: doc2mark.workbook.SheetChart

.. autoclass:: doc2mark.workbook.ChartSeries

.. autoexception:: doc2mark.WorkbookError

.. autoexception:: doc2mark.InvalidWorkbookError

.. autoexception:: doc2mark.WorkbookLimitError
