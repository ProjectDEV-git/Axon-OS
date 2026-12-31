/* Axon OS — Calamares installer slideshow
 * Shown while packages are being installed.
 * Requires Qt 5.15+ / QtQuick 2.15 (ships with Calamares on Ubuntu 22.04+).
 */

import QtQuick 2.15
import QtQuick.Controls 2.15
import Calamares.Slideshow 1.0

Presentation {
    id: presentation

    // -----------------------------------------------------------------------
    // Auto-advance every 6 seconds
    // -----------------------------------------------------------------------
    Timer {
        id:       slideTimer
        interval: 6000
        running:  presentation.activatedInCalamares
        repeat:   true
        onTriggered: presentation.goToNextSlide()
    }

    // -----------------------------------------------------------------------
    // Shared slide properties
    // -----------------------------------------------------------------------
    property color bgColor:      "#24262D"
    property color accentColor:  "#DB9280"
    property color textPrimary:  "#F1EFEA"
    property color textSecondary:"#C0BFBD"
    property string fontFamily:  "Inter, sans-serif"

    // -----------------------------------------------------------------------
    // Slide 1 — Welcome to Axon OS
    // -----------------------------------------------------------------------
    Slide {
        Rectangle {
            anchors.fill: parent
            color: presentation.bgColor

            Column {
                anchors.centerIn: parent
                spacing: 20

                // Accent bar
                Rectangle {
                    width: 48
                    height: 4
                    radius: 2
                    color: presentation.accentColor
                    anchors.horizontalCenter: parent.horizontalCenter
                }

                Text {
                    text: "Welcome to Axon OS"
                    font.family: presentation.fontFamily
                    font.pixelSize: 38
                    font.weight: Font.Bold
                    color: presentation.textPrimary
                    anchors.horizontalCenter: parent.horizontalCenter
                }

                Text {
                    text: "An AI-native Linux desktop that runs AI on this computer by default"
                    font.family: presentation.fontFamily
                    font.pixelSize: 16
                    color: presentation.textSecondary
                    anchors.horizontalCenter: parent.horizontalCenter
                }

                Text {
                    text: "Your system is being installed.\nSit back while we set everything up."
                    font.family: presentation.fontFamily
                    font.pixelSize: 14
                    color: presentation.textSecondary
                    horizontalAlignment: Text.AlignHCenter
                    anchors.horizontalCenter: parent.horizontalCenter
                    lineHeight: 1.5
                }
            }
        }
    }

    // -----------------------------------------------------------------------
    // Slide 2 — AI-Powered Desktop
    // -----------------------------------------------------------------------
    Slide {
        Rectangle {
            anchors.fill: parent
            color: presentation.bgColor

            Column {
                anchors.centerIn: parent
                spacing: 24

                Rectangle {
                    width: 72
                    height: 72
                    radius: 18
                    color: "#1C1E23"
                    border.color: presentation.accentColor
                    border.width: 2
                    anchors.horizontalCenter: parent.horizontalCenter

                    Text {
                        anchors.centerIn: parent
                        text: "AI"
                        font.family: presentation.fontFamily
                        font.pixelSize: 26
                        font.weight: Font.Bold
                        color: presentation.accentColor
                    }
                }

                Text {
                    text: "AI-Powered Desktop"
                    font.family: presentation.fontFamily
                    font.pixelSize: 34
                    font.weight: Font.Bold
                    color: presentation.textPrimary
                    anchors.horizontalCenter: parent.horizontalCenter
                }

                Column {
                    spacing: 12
                    anchors.horizontalCenter: parent.horizontalCenter

                    Repeater {
                        model: [
                            "Intent Bar — type what you want, AI does the rest",
                            "Axon AI Panel — context-aware assistant always at hand",
                            "Ollama integration — powerful local models, no cloud needed"
                        ]

                        Row {
                            spacing: 10
                            anchors.horizontalCenter: parent.horizontalCenter

                            Rectangle {
                                width: 6
                                height: 6
                                radius: 3
                                color: presentation.accentColor
                                anchors.verticalCenter: parent.verticalCenter
                            }

                            Text {
                                text: modelData
                                font.family: presentation.fontFamily
                                font.pixelSize: 14
                                color: presentation.textSecondary
                            }
                        }
                    }
                }
            }
        }
    }

    // -----------------------------------------------------------------------
    // Slide 3 — Zero Cloud Required
    // -----------------------------------------------------------------------
    Slide {
        Rectangle {
            anchors.fill: parent
            color: presentation.bgColor

            Column {
                anchors.centerIn: parent
                spacing: 20

                Text {
                    text: "No cloud account needed"
                    font.family: presentation.fontFamily
                    font.pixelSize: 36
                    font.weight: Font.Bold
                    color: presentation.textPrimary
                    anchors.horizontalCenter: parent.horizontalCenter
                }

                Text {
                    text: "Local models run on your hardware.\nCloud providers are optional, and Axon shows when one is used."
                    font.family: presentation.fontFamily
                    font.pixelSize: 16
                    color: presentation.textSecondary
                    horizontalAlignment: Text.AlignHCenter
                    anchors.horizontalCenter: parent.horizontalCenter
                    lineHeight: 1.6
                }

                // Feature tags
                Row {
                    spacing: 12
                    anchors.horizontalCenter: parent.horizontalCenter

                    Repeater {
                        model: ["Local by default", "Works offline", "Open source"]

                        Rectangle {
                            height: 32
                            width: tagLabel.implicitWidth + 24
                            radius: 16
                            color: "#1C1E23"
                            border.color: presentation.accentColor
                            border.width: 1

                            Text {
                                id: tagLabel
                                anchors.centerIn: parent
                                text: modelData
                                font.family: presentation.fontFamily
                                font.pixelSize: 13
                                color: presentation.accentColor
                            }
                        }
                    }
                }

                // Divider
                Rectangle {
                    width: 200
                    height: 1
                    color: "#494A4F"
                    anchors.horizontalCenter: parent.horizontalCenter
                }

                Text {
                    text: "Installation almost complete..."
                    font.family: presentation.fontFamily
                    font.pixelSize: 13
                    color: presentation.textSecondary
                    anchors.horizontalCenter: parent.horizontalCenter
                    opacity: 0.7
                }
            }
        }
    }
}
