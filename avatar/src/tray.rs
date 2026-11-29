//! Mr. Kiri's icon in the bar's tray, for hiding him and bringing him back.
//!
//! A tray icon is not drawn by the program itself: the program offers a small object on the
//! session's message bus (D-Bus) that says "I am an item, here is my icon", and the bar draws it
//! and reports clicks. This is the StatusNotifierItem protocol that KDE started and most bars
//! speak. It is done here with GIO, which GTK already brings: no extra library.
//!
//! The item has no menu. A left click (and a right click) hides or shows him; a middle click
//! moves him to the next monitor.

use gtk::gio;
use gtk::glib;
use gtk::glib::prelude::*;
use gtk::prelude::*;
use gtk4 as gtk;

const ITEM_PATH: &str = "/StatusNotifierItem";
const ITEM_INTERFACE: &str = "org.kde.StatusNotifierItem";
const WATCHER: &str = "org.kde.StatusNotifierWatcher";

const INTERFACE_XML: &str = r#"<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="u" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="Activate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="SecondaryActivate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="ContextMenu"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="Scroll"><arg name="delta" type="i" direction="in"/><arg name="orientation" type="s" direction="in"/></method>
    <signal name="NewIcon"/>
    <signal name="NewStatus"><arg name="status" type="s"/></signal>
  </interface>
</node>"#;

/// What the user did with the tray icon.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Click {
    /// Left or right click: hide him, or bring him back.
    Toggle,
    /// Middle click: move him to the next monitor.
    NextMonitor,
}

/// One icon size for the tray: width, height, and the pixels as the tray wants them (see `head::tray_icon`).
pub type Icon = (i32, i32, Vec<u8>);

/// Which click a method of the tray protocol means; None for the ones that do nothing here.
pub fn click_for(method: &str) -> Option<Click> {
    match method {
        "Activate" | "ContextMenu" => Some(Click::Toggle),
        "SecondaryActivate" => Some(Click::NextMonitor),
        _ => None,
    }
}

/// Put the icon in the tray. Returns false when there is no bus or no tray to show it in; the
/// avatar works the same without one.
pub fn install(app: &gtk::Application, icons: Vec<Icon>, on_click: impl Fn(Click) + 'static) -> bool {
    let Some(connection) = app.dbus_connection() else { return false };
    let Ok(node) = gio::DBusNodeInfo::for_xml(INTERFACE_XML) else { return false };
    let Some(interface) = node.lookup_interface(ITEM_INTERFACE) else { return false };

    let registered = connection
        .register_object(ITEM_PATH, &interface)
        .method_call(move |_, _, _, _, method, _, invocation| {
            if let Some(click) = click_for(method) {
                on_click(click);
            }
            invocation.return_value(None);
        })
        .property(move |_, _, _, _, property| match property {
            "Category" => "ApplicationStatus".to_variant(),
            "Id" => "kiri-avatar".to_variant(),
            "Title" => "Mr. Kiri".to_variant(),
            "Status" => "Active".to_variant(),
            "WindowId" => 0u32.to_variant(),
            "IconPixmap" => icons.to_variant(),
            "ToolTip" => (String::new(), Vec::<Icon>::new(), "Mr. Kiri".to_string(), "Click: hide or show. Middle click: other monitor.".to_string()).to_variant(),
            "ItemIsMenu" => false.to_variant(),
            "Menu" => glib::variant::ObjectPath::try_from("/".to_string()).map(|p| p.to_variant()).unwrap_or_else(|_| "".to_variant()),
            _ => String::new().to_variant(), // IconName, OverlayIconName, AttentionIconName: not used
        })
        .build();
    if registered.is_err() {
        return false;
    }
    // Tell the bar's tray about the item. If no tray is running, the call fails and nothing more happens.
    let Some(name) = connection.unique_name() else { return false };
    connection.call(
        Some(WATCHER),
        "/StatusNotifierWatcher",
        WATCHER,
        "RegisterStatusNotifierItem",
        Some(&(name.as_str(),).to_variant()),
        None,
        gio::DBusCallFlags::NONE,
        2000,
        gio::Cancellable::NONE,
        |_| {},
    );
    true
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn clicks_mean_what_the_guide_says() {
        assert_eq!(click_for("Activate"), Some(Click::Toggle));
        assert_eq!(click_for("ContextMenu"), Some(Click::Toggle));
        assert_eq!(click_for("SecondaryActivate"), Some(Click::NextMonitor));
        assert_eq!(click_for("Scroll"), None);
        assert_eq!(click_for("Quit"), None);
    }

    #[test]
    fn the_description_of_the_item_is_valid() {
        // GIO parses this when the avatar starts; a typo would silently mean "no tray icon".
        let node = gtk::gio::DBusNodeInfo::for_xml(INTERFACE_XML).expect("valid introspection XML");
        assert!(node.lookup_interface(ITEM_INTERFACE).is_some());
        for needed in ["IconPixmap", "Status", "Activate", "SecondaryActivate", "ContextMenu"] {
            assert!(INTERFACE_XML.contains(&format!("name=\"{needed}\"")), "{needed}");
        }
    }
}
