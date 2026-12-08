import bb.cascades 1.4

Page {
    id: settingsPage
    property bool populatingLang: false
    function t(key) { var l = recorderController.language; var _r = i18n.revision; return recorderController.label(key); }
    function rebuildLanguageOptions() {
        populatingLang = true;
        langDropDown.removeAll();
        var langs = i18n.availableLanguages;
        var sel = 0;
        for (var i = 0; i < langs.length; i++) {
            var opt = langOptionDef.createObject(langDropDown);
            opt.text = langs[i].name;
            opt.value = langs[i].code;
            langDropDown.add(opt);
            if (langs[i].code === i18n.language) {
                sel = i;
            }
        }
        langDropDown.selectedIndex = sel;
        populatingLang = false;
    }
    attachedObjects: [
        ComponentDefinition {
            id: langOptionDef
            Option {
                text: ""
                value: ""
            }
        }
    ]
    onCreationCompleted: {
        rebuildLanguageOptions();
        i18n.languageChanged.connect(settingsPage.rebuildLanguageOptions);
    }

    titleBar: TitleBar { title: settingsPage.t("settings") }

    ScrollView {
        scrollViewProperties.scrollMode: ScrollMode.Vertical
        Container {
            leftPadding: 24
            rightPadding: 24
            topPadding: 16
            bottomPadding: 32

            Container {
                layout: StackLayout { orientation: LayoutOrientation.LeftToRight }
                horizontalAlignment: HorizontalAlignment.Fill
                topPadding: 8
                bottomPadding: 4
                Label {
                    text: settingsPage.t("auto_record")
                    multiline: true
                    verticalAlignment: VerticalAlignment.Center
                    layoutProperties: StackLayoutProperties { spaceQuota: 1.0 }
                    textFormat: TextFormat.Plain
                }
                ToggleButton {
                    checked: recorderController.autoRecord
                    enabled: recorderController.installed && !recorderController.busy
                    verticalAlignment: VerticalAlignment.Center
                    onCheckedChanged: {
                        if (checked !== recorderController.autoRecord) {
                            recorderController.setAutoRecord(checked);
                        }
                    }
                }
            }

            Label {
                visible: !recorderController.autoRecord
                text: settingsPage.t("auto_record_off_hint")
                multiline: true
                textStyle.fontSize: FontSize.Small
                textFormat: TextFormat.Plain
                bottomPadding: 8
            }

            Container {
                layout: StackLayout { orientation: LayoutOrientation.LeftToRight }
                horizontalAlignment: HorizontalAlignment.Fill
                topPadding: 8
                bottomPadding: 4
                Label {
                    text: settingsPage.t("led_indicator")
                    multiline: true
                    verticalAlignment: VerticalAlignment.Center
                    layoutProperties: StackLayoutProperties { spaceQuota: 1.0 }
                    textFormat: TextFormat.Plain
                }
                ToggleButton {
                    checked: recorderController.ledIndicator
                    enabled: recorderController.installed && !recorderController.busy
                    verticalAlignment: VerticalAlignment.Center
                    onCheckedChanged: {
                        if (checked !== recorderController.ledIndicator) {
                            recorderController.setLedIndicator(checked);
                        }
                    }
                }
            }

            Label {
                text: settingsPage.t("led_indicator_hint")
                multiline: true
                textStyle.fontSize: FontSize.XSmall
                textFormat: TextFormat.Plain
                bottomPadding: 12
            }

            Divider {}

            CheckBox {
                text: settingsPage.t("include_number")
                checked: recorderController.includeNumber
                enabled: recorderController.installed && !recorderController.busy
                onCheckedChanged: {
                    if (checked !== recorderController.includeNumber) {
                        recorderController.setIncludeNumber(checked);
                    }
                }
            }

            DropDown {
                title: settingsPage.t("storage_title")
                enabled: recorderController.installed && !recorderController.busy
                options: [
                    Option {
                        text: settingsPage.t("storage_internal")
                        value: "internal"
                        selected: recorderController.storageLocation === "internal"
                    },
                    Option {
                        text: settingsPage.t("storage_sd")
                        value: "sdcard"
                        enabled: recorderController.sdAvailable
                        selected: recorderController.storageLocation === "sdcard"
                    }
                ]
                onSelectedOptionChanged: {
                    if (selectedOption && selectedOption.value !== recorderController.storageLocation) {
                        recorderController.setStorageLocation(selectedOption.value);
                    }
                }
            }

            DropDown {
                id: langDropDown
                title: settingsPage.t("language")
                onSelectedOptionChanged: {
                    if (!settingsPage.populatingLang && selectedOption && selectedOption.value !== i18n.language) {
                        recorderController.language = selectedOption.value;
                    }
                }
            }

            Divider {}

            Button {
                visible: recorderController.volteInstalled
                enabled: !recorderController.busy
                horizontalAlignment: HorizontalAlignment.Fill
                text: recorderController.volteTapConfigured ? settingsPage.t("disable_volte_tap") : settingsPage.t("enable_volte_tap")
                onClicked: recorderController.setVolteTap(!recorderController.volteTapConfigured)
            }

            Button {
                visible: recorderController.installed
                enabled: !recorderController.busy
                horizontalAlignment: HorizontalAlignment.Fill
                text: settingsPage.t("uninstall")
                onClicked: recorderController.uninstallService()
            }
        }
    }
}
