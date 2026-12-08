#include "i18n.h"
#include "recordercontroller.h"
#include "supportcontroller.h"
#include <bb/cascades/Application>
#include <bb/cascades/QmlDocument>
#include <bb/cascades/AbstractPane>

using namespace bb::cascades;

int main(int argc, char **argv) {
    Application app(argc, argv);
    I18n i18n("OctoLab", "bb10recorder", &app);
    RecorderController controller(&i18n, &app);
    SupportController support;
    QmlDocument *qml = QmlDocument::create("asset:///main.qml").parent(&app);
    qml->setContextProperty("i18n", &i18n);
    qml->setContextProperty("recorderController", &controller);
    qml->setContextProperty("supportController", &support);
    AbstractPane *root = qml->createRootObject<AbstractPane>();
    Application::instance()->setScene(root);
    controller.refresh();
    return Application::exec();
}
