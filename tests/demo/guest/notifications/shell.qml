import QtQuick
import QtQuick.Effects
import QtQuick.Layouts
import Quickshell
import Quickshell.Wayland
import Quickshell.Services.Notifications

// The notifications of the recordings: a real notification daemon, a small copy of mine (Quickshell, in my dotfiles).
// Glass cards at the top right, newest first, that ask sway for blur behind them, in the layer namespace
// "notifications" that /etc/sway/permissions hides from captures
ShellRoot {
    id: root

    readonly property string font: "Inter"
    // How much of what is behind shows through. Mine is 0.72; more opaque reads better in a small picture
    readonly property real opacity: Number(Quickshell.env("CARD_OPACITY") || "0.84")
    readonly property color glass: Qt.rgba(0.165, 0.169, 0.196, opacity)
    readonly property var palette: ["#bd93f9", "#ff79c6", "#8be9fd", "#50fa7b", "#ffb86c", "#f1fa8c"]

    ListModel {
        id: popups
    }

    NotificationServer {
        bodySupported: true
        actionsSupported: false
        onNotification: n => {
            n.tracked = true;
            popups.insert(0, {
                app: n.appName || "Notification",
                summary: n.summary,
                body: n.body
            });
        }
    }

    PanelWindow {
        id: window

        visible: popups.count > 0
        // On the focused monitor, or on this one
        screen: Quickshell.screens.find(s => s.name === Quickshell.env("NOTIFICATION_SCREEN")) ?? null
        color: "transparent"
        implicitWidth: 392 + 48
        // As tall as the cards, as in my dotfiles: the room under them stays in the picture
        implicitHeight: column.implicitHeight + 16 + 24
        exclusionMode: ExclusionMode.Normal
        exclusiveZone: 0
        anchors {
            top: true
            right: true
        }
        // NOTIFICATION_TOP: lower, for a recording where the card has to be over something bright
        margins.top: Number(Quickshell.env("NOTIFICATION_TOP") || "0")
        mask: Region {}
        WlrLayershell.namespace: Quickshell.env("NOTIFICATION_NAMESPACE") || "notifications"
        WlrLayershell.layer: WlrLayer.Overlay
        WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

        BackgroundEffect.blurRegion: Region {
            regions: {
                popups.count; repeater.count;
                const list = [];
                for (let i = 0; i < repeater.count; i++) {
                    const item = repeater.itemAt(i);
                    // Only once the card is shown: a region the window isn't yet as tall as shows nothing for a frame
                    if (item?.shown)
                        list.push(item.blur);
                }
                return list;
            }
        }

        ColumnLayout {
            id: column
            x: 24
            y: 16
            width: 392
            spacing: 10

            Repeater {
                id: repeater
                model: popups

                Item {
                    id: card
                    required property string app
                    required property string summary
                    required property string body

                    Layout.fillWidth: true
                    implicitHeight: surface.height

                    // Slides in from the right: the blur follows it
                    readonly property Region blur: Region {
                        x: column.x + card.x + slide.x
                        y: column.y + card.y
                        width: surface.width
                        height: surface.height
                        radius: 18
                    }
                    transform: Translate {
                        id: slide
                        x: 40
                    }
                    // A moment for the window to grow to the card, then the card and its blur, in the same frame
                    property bool shown: false
                    opacity: shown ? 1 : 0
                    Timer {
                        interval: 80
                        running: true
                        onTriggered: {
                            card.shown = true;
                            appear.start();
                        }
                    }
                    NumberAnimation {
                        id: appear
                        target: slide
                        property: "x"
                        to: 0
                        duration: 260
                        easing.type: Easing.OutBack
                        easing.overshoot: 0.9
                    }

                    Rectangle {
                        id: surface
                        width: parent.width
                        height: content.implicitHeight + 28
                        radius: 18
                        color: root.glass
                        border.width: 1
                        border.color: Qt.rgba(1, 1, 1, 0.10)
                        layer.enabled: true
                        layer.effect: MultiEffect {
                            shadowEnabled: true
                            shadowColor: Qt.rgba(0, 0, 0, 0.55)
                            shadowBlur: 0.9
                            shadowVerticalOffset: 5
                            blurMax: 28
                        }

                        RowLayout {
                            id: content
                            x: 14
                            y: 14
                            width: parent.width - 28
                            spacing: 12

                            // The app's first letter on its color
                            Rectangle {
                                Layout.alignment: Qt.AlignTop
                                implicitWidth: 38
                                implicitHeight: 38
                                radius: 11
                                color: {
                                    let hash = 0;
                                    for (const c of card.app)
                                        hash = (hash * 31 + c.charCodeAt(0)) >>> 0;
                                    return root.palette[hash % root.palette.length];
                                }
                                Text {
                                    anchors.centerIn: parent
                                    text: card.app.charAt(0).toUpperCase()
                                    color: "#1e1f25"
                                    font.family: root.font
                                    font.pixelSize: 18
                                    font.weight: Font.Bold
                                }
                            }

                            ColumnLayout {
                                spacing: 2
                                Layout.fillWidth: true

                                RowLayout {
                                    Layout.fillWidth: true
                                    Text {
                                        text: card.app
                                        color: Qt.rgba(0.95, 0.95, 0.97, 0.70)
                                        font.family: root.font
                                        font.pixelSize: 12
                                        font.weight: Font.Medium
                                        Layout.fillWidth: true
                                    }
                                    Text {
                                        text: "now"
                                        color: Qt.rgba(0.95, 0.95, 0.97, 0.46)
                                        font.family: root.font
                                        font.pixelSize: 12
                                    }
                                }
                                Text {
                                    text: card.summary
                                    color: "#f2f3f7"
                                    font.family: root.font
                                    font.pixelSize: 14
                                    font.weight: Font.DemiBold
                                    wrapMode: Text.Wrap
                                    Layout.fillWidth: true
                                }
                                Text {
                                    visible: text !== ""
                                    text: card.body
                                    color: Qt.rgba(0.95, 0.95, 0.97, 0.78)
                                    font.family: root.font
                                    font.pixelSize: 13
                                    lineHeight: 1.12
                                    wrapMode: Text.Wrap
                                    Layout.fillWidth: true
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
