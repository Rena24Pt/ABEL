//! Mr. Kiri's icon in the bar's tray, for hiding him and bringing him back.
//!
//! A tray icon is not drawn by the program itself: the program offers a small object on the
//! session's message bus (D-Bus) that says "I am an item, here is my icon", and the bar draws it
//! and reports clicks. This is the StatusNotifierItem protocol that KDE started and most bars
//! speak. It is done here with GIO, which GTK already brings: no extra library.
//!
//! A left click hides or shows him, a middle click moves him to the next monitor, and a right
//! click opens a small menu with the same things by name. The menu is a second object on the bus
//! (the "dbusmenu" protocol): the bar asks for its entries and reports which one was chosen.

use gtk::gio;
use gtk::glib;
use gtk::glib::prelude::*;
use gtk::prelude::*;
use gtk4 as gtk;

const ITEM_PATH: &str = "/StatusNotifierItem";
const ITEM_INTERFACE: &str = "org.kde.StatusNotifierItem";
const WATCHER: &str = "org.kde.StatusNotifierWatcher";
const MENU_PATH: &str = "/MenuBar";
const MENU_INTERFACE: &str = "com.canonical.dbusmenu";

const MENU_XML: &str = r#"<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/><arg name="recursionDepth" type="i" direction="in"/><arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/><arg name="layout" type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/><arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty"><arg name="id" type="i" direction="in"/><arg name="name" type="s" direction="in"/><arg name="value" type="v" direction="out"/></method>
    <method name="Event"><arg name="id" type="i" direction="in"/><arg name="eventId" type="s" direction="in"/><arg name="data" type="v" direction="in"/><arg name="timestamp" type="u" direction="in"/></method>
    <method name="EventGroup"><arg name="events" type="a(isvu)" direction="in"/><arg name="idErrors" type="ai" direction="out"/></method>
    <method name="AboutToShow"><arg name="id" type="i" direction="in"/><arg name="needUpdate" type="b" direction="out"/></method>
    <method name="AboutToShowGroup"><arg name="ids" type="ai" direction="in"/><arg name="updatesNeeded" type="ai" direction="out"/><arg name="idErrors" type="ai" direction="out"/></method>
    <signal name="LayoutUpdated"><arg name="revision" type="u"/><arg name="parent" type="i"/></signal>
  </interface>
</node>"#;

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
    /// From the menu: switch between the full body and the head.
    Shape,
    /// From the menu: open or close the chat box.
    Chat,
    /// From the menu: "not here", he goes somewhere else.
    Away,
    /// From the menu: do not disturb, on or off.
    Quiet,
}

/// What the menu's wording depends on.
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct MenuState {
    pub hidden: bool,
    pub head: bool,
    pub chat_open: bool,
    pub quiet: bool,
}

/// The menu's entries right now: (id, label). The labels are fixed texts chosen by the state.
pub fn menu_entries(state: MenuState) -> [(i32, &'static str); 6] {
    [
        (5, "Not here (go somewhere else)"),
        (6, if state.quiet { "Do not disturb: on (turn off)" } else { "Do not disturb" }),
        (1, if state.hidden { "Show Mr. Kiri" } else { "Hide Mr. Kiri" }),
        (2, if state.head { "Full body" } else { "Head only" }),
        (3, "Move to the other monitor"),
        (4, if state.chat_open { "Close the chat box" } else { "Open the chat box" }),
    ]
}

/// What choosing the entry with this id means.
pub fn menu_click(id: i32) -> Option<Click> {
    match id {
        1 => Some(Click::Toggle),
        2 => Some(Click::Shape),
        3 => Some(Click::NextMonitor),
        4 => Some(Click::Chat),
        5 => Some(Click::Away),
        6 => Some(Click::Quiet),
        _ => None,
    }
}

/// The whole menu in the form the protocol wants, written as GVariant text: a root with one child
/// per entry. Only this file's own fixed labels go into it.
pub fn menu_layout(revision: u32, state: MenuState) -> String {
    let children: Vec<String> = menu_entries(state).iter().map(|(id, label)| format!("<({id}, {{'label': <'{label}'>, 'enabled': <true>, 'visible': <true>}}, @av [])>")).collect();
    format!("(uint32 {revision}, (0, {{'children-display': <'submenu'>}}, [{}]))", children.join(", "))
}

/// The entries' properties for a request about several of them (`ids` empty: all).
pub fn menu_properties(ids: &[i32], state: MenuState) -> String {
    let wanted: Vec<String> = menu_entries(state)
        .iter()
        .filter(|(id, _)| ids.is_empty() || ids.contains(id))
        .map(|(id, label)| format!("({id}, {{'label': <'{label}'>, 'enabled': <true>, 'visible': <true>}})"))
        .collect();
    format!("(@a(ia{{sv}}) [{}],)", wanted.join(", "))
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
pub fn install(app: &gtk::Application, icons: Vec<Icon>, state: impl Fn() -> MenuState + 'static, on_click: impl Fn(Click) + 'static) -> bool {
    let Some(connection) = app.dbus_connection() else { return false };
    let on_click = std::rc::Rc::new(on_click);
    let menu_click_handler = on_click.clone();
    let revision = std::rc::Rc::new(std::cell::Cell::new(1u32));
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
            "ToolTip" => (String::new(), Vec::<Icon>::new(), "Mr. Kiri".to_string(), "Click: hide or show. Middle click: other monitor. Right click: menu.".to_string()).to_variant(),
            "ItemIsMenu" => false.to_variant(),
            "Menu" => glib::variant::ObjectPath::try_from(MENU_PATH.to_string()).map(|p| p.to_variant()).unwrap_or_else(|_| "".to_variant()),
            _ => String::new().to_variant(), // IconName, OverlayIconName, AttentionIconName: not used
        })
        .build();
    if registered.is_err() {
        return false;
    }

    // The menu. Its wording follows his state, so the bar is told the layout changed after every choice.
    let menu = gio::DBusNodeInfo::for_xml(MENU_XML).ok().and_then(|node| node.lookup_interface(MENU_INTERFACE));
    if let Some(menu) = menu {
        let text = |text: String, kind: &str| glib::Variant::parse(Some(glib::VariantTy::new(kind).expect("a valid type")), &text).ok();
        let _ = connection
            .register_object(MENU_PATH, &menu)
            .method_call(move |connection, _, _, _, method, parameters, invocation| {
                let chosen = |id: i32, event: &str| {
                    if event == "clicked" && let Some(click) = menu_click(id) {
                        menu_click_handler(click);
                    }
                };
                let reply = match method {
                    "GetLayout" => {
                        revision.set(revision.get().wrapping_add(1));
                        text(menu_layout(revision.get(), state()), "(u(ia{sv}av))")
                    }
                    "GetGroupProperties" => {
                        let ids = parameters.child_value(0).get::<Vec<i32>>().unwrap_or_default();
                        text(menu_properties(&ids, state()), "(a(ia{sv}))")
                    }
                    "GetProperty" => {
                        let id = parameters.child_value(0).get::<i32>().unwrap_or(0);
                        let label = menu_entries(state()).iter().find(|(entry, _)| *entry == id).map_or("", |(_, label)| label);
                        Some((label.to_variant(),).to_variant())
                    }
                    "Event" => {
                        let id = parameters.child_value(0).get::<i32>().unwrap_or(0);
                        let event = parameters.child_value(1).get::<String>().unwrap_or_default();
                        chosen(id, &event);
                        let _ = connection.emit_signal(None, MENU_PATH, MENU_INTERFACE, "LayoutUpdated", Some(&(revision.get().wrapping_add(1), 0i32).to_variant()));
                        None
                    }
                    "EventGroup" => {
                        for event in parameters.child_value(0).iter() {
                            let id = event.child_value(0).get::<i32>().unwrap_or(0);
                            chosen(id, &event.child_value(1).get::<String>().unwrap_or_default());
                        }
                        text("(@ai [],)".into(), "(ai)")
                    }
                    "AboutToShow" => Some((true,).to_variant()), // always fetch the entries again: the wording may have changed
                    "AboutToShowGroup" => text("(@ai [], @ai [])".into(), "(aiai)"),
                    _ => None,
                };
                invocation.return_value(reply.as_ref());
            })
            .property(|_, _, _, _, property| match property {
                "Version" => 3u32.to_variant(),
                "TextDirection" => "ltr".to_variant(),
                "Status" => "normal".to_variant(),
                _ => Vec::<String>::new().to_variant(), // IconThemePath
            })
            .build();
    }
    // Tell the bar's tray about the item, now and every time a tray appears: the avatar may start
    // before the bar does, and a bar that restarts has forgotten every item.
    let Some(name) = connection.unique_name() else { return false };
    let watch = gio::bus_watch_name_on_connection(
        &connection,
        WATCHER,
        gio::BusNameWatcherFlags::NONE,
        move |connection, _, _| {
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
        },
        |_, _| {},
    );
    let _ = watch; // watched for as long as the program runs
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
    fn the_menu_names_what_a_choice_would_do_now() {
        let labels = |state| menu_entries(state).map(|(_, label)| label);
        assert_eq!(labels(MenuState::default()), ["Not here (go somewhere else)", "Do not disturb", "Hide Mr. Kiri", "Head only", "Move to the other monitor", "Open the chat box"]);
        assert_eq!(labels(MenuState { hidden: true, head: true, chat_open: true, quiet: true })[1..], ["Do not disturb: on (turn off)", "Show Mr. Kiri", "Full body", "Move to the other monitor", "Close the chat box"]);
        assert_eq!([1, 2, 3, 4, 5, 6, 9].map(menu_click), [Some(Click::Toggle), Some(Click::Shape), Some(Click::NextMonitor), Some(Click::Chat), Some(Click::Away), Some(Click::Quiet), None]);
    }

    #[test]
    fn the_menu_is_written_in_the_form_the_protocol_wants() {
        let layout_type = glib::VariantTy::new("(u(ia{sv}av))").unwrap();
        let layout = glib::Variant::parse(Some(layout_type), &menu_layout(7, MenuState::default())).expect("a valid layout");
        assert_eq!(layout.child_value(0).get::<u32>(), Some(7));
        let root = layout.child_value(1);
        assert_eq!(root.child_value(0).get::<i32>(), Some(0));
        assert_eq!(root.child_value(2).n_children(), 6);
        let first = root.child_value(2).child_value(0).as_variant().expect("a boxed entry");
        assert_eq!(first.child_value(0).get::<i32>(), Some(5));

        let properties_type = glib::VariantTy::new("(a(ia{sv}))").unwrap();
        let all = glib::Variant::parse(Some(properties_type), &menu_properties(&[], MenuState::default())).expect("valid properties");
        assert_eq!(all.child_value(0).n_children(), 6);
        let some = glib::Variant::parse(Some(properties_type), &menu_properties(&[2, 4, 77], MenuState::default())).unwrap();
        assert_eq!(some.child_value(0).n_children(), 2);
        assert!(gtk::gio::DBusNodeInfo::for_xml(MENU_XML).unwrap().lookup_interface(MENU_INTERFACE).is_some());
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
