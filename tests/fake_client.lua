-- A stand-in for the parts of the RuneScape Client API that the BankList plugin uses.
-- Using anything else raises an error, so a call that is not in Jagex's documentation is noticed.
-- Usage: lua fake_client.lua <plugin folder> <longest text a box keeps> <script to run after loading>
local folder, longest, script = arg[1], tonumber(arg[2]), arg[3]
package.path = folder .. "/?.lua"

local function strict(what, fields)
    return setmetatable(fields, { __index = function(_, key) error(what .. " has no " .. tostring(key), 2) end })
end

made = { buttons = {}, texts = {} }
local function class(kind, properties, methods)
    methods = methods or {}
    for _, name in ipairs { "SetSize", "SetPos" } do methods[name] = function() end end
    function methods:Subscribe(hook, callback) rawset(self, hook, callback) end
    return strict("ui." .. kind, { new = function(parent)
        assert(parent, kind .. " needs a parent")
        local values = { hidden = false, content = "", label = "", stylesheetID = 0, font = 0 }
        local component = setmetatable({}, {
            __index = function(_, key)
                if methods[key] then return methods[key] end
                assert(properties[key] or key == "hidden", kind .. " has no " .. key)
                return values[key]
            end,
            __newindex = function(_, key, value)
                assert(properties[key] or key == "hidden", kind .. " has no " .. key)
                if key == "content" and kind == "InputField" then value = value:sub(1, longest) end
                values[key] = value
            end,
        })
        if kind == "Button" then table.insert(made.buttons, component) end
        if kind == "Text" then table.insert(made.texts, component) end
        if kind == "GroupBox" then made.window = component end
        if kind == "InputField" then made.box = component end
        return component
    end })
end
ui = strict("ui", {
    Interfaces = { GetComponent = function(_, which) return { which } end },
    Text = class("Text", { content = true, font = true }),
    Button = class("Button", { label = true, stylesheetID = true }),
    GroupBox = class("GroupBox", { stylesheetID = true }, { SetHeaderLayout = function() end }),
    InputField = class("InputField", { content = true, stylesheetID = true }, { Setup = function() end }),
    Hook = strict("ui.Hook", { ONBUTTONPRESSED = "pressed" }),
    GroupBoxHeaderAlignMode = strict("GroupBoxHeaderAlignMode", { LEFT = 0 }),
    TextContentVisibilityMode = strict("TextContentVisibilityMode", { VISIBLE = 0 }),
    InputFieldFilterMode = strict("InputFieldFilterMode", { NONE = 0 }),
})
id = strict("id", {
    Component = strict("id.Component", { TOPLEVEL_V2__PLUGIN_BUILD_LAYER_TOP = 1 }),
    StyleSheet = strict("id.StyleSheet", { DEFAULT = 1, BUTTON_DEFAULT = 2, INPUT_DEFAULT = 3 }),
    Font = strict("id.Font", { MUSEO_SANS_15PT_REGULAR = 1 }),
})
config = strict("config", { Inv = strict("config.Inv", { BANK = { id = 95 }, INV = { id = 93 } }) })

local listeners = {}
local function event(name)
    return strict("Event." .. name, { Subscribe = function(_, callback) listeners[name] = callback end })
end
Event = strict("Event", {
    InventoryAdded = event("InventoryAdded"), InventoryUpdated = event("InventoryUpdated"),
    ServerLogic = event("ServerLogic"),
})

bank, reads = nil, 0
Inventory = strict("Inventory", { Find = function(which)
    assert(which == config.Inv.BANK)
    reads = reads + 1
    return bank and { isValid = true, GetSlots = function() return bank end }
end })

-- What the script uses.
function slot(number, count, name) return { obj = { id = number, name = name or ("Item " .. number) }, count = count } end
function fire(name, inventory) listeners[name](inventory and { inv = config.Inv[inventory] }) end
function press(label)
    for _, button in ipairs(made.buttons) do
        if button.label == label then return rawget(button, "pressed")() end
    end
    error("no button " .. label)
end

dofile(folder .. "/main.lua")
assert(load(script))()
