def pytest_sessionfinish(session, exitstatus):
    """Close Qt deterministically so Windows does not crash after a successful suite."""
    try:
        import shiboken6
        from PySide6.QtCore import QCoreApplication, QEvent, Qt, QThreadPool
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None:
            QThreadPool.globalInstance().waitForDone(5000)
            for widget in QApplication.topLevelWidgets():
                widget.close()
                if widget.windowType() != Qt.WindowType.Popup:  # o dono (QCompleter) a destrói
                    widget.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            app.processEvents()
            app.quit()
            shiboken6.delete(app)
    except Exception:
        # Test results must not be replaced by an optional GUI teardown error.
        pass
