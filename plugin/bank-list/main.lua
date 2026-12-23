-- BankList: shows what is in your bank and gives you a list to copy into the Bank sorter page.
-- It only reads the bank. It never moves items, clicks, types or sends anything anywhere.

local list = require("list")

local ROWS = 12          -- item names shown at once
local WIDTH = 340        -- width of the window
local LONGEST_TEXT = 4000

local partSize = 400     -- items in each piece of text to copy
local items = {}         -- the bank as last read
local placeholders = 0
local parts = {}         -- the text to copy, in pieces
local part, page = 1, 1  -- the piece and the page of names on show
local bankChanged = true -- the bank needs reading on the next game tick

---------------------------------------------------------------------------------------------
-- Building the window
---------------------------------------------------------------------------------------------

local screen = ui.Interfaces:GetComponent(id.Component.TOPLEVEL_V2__PLUGIN_BUILD_LAYER_TOP)

local function newText(parent, x, y, width, content)
    local text = ui.Text.new(parent)
    text:SetSize(width, 18)
    text:SetPos(x, y)
    text.font = id.Font.MUSEO_SANS_15PT_REGULAR
    text.content = content
    return text
end

local function newButton(parent, x, y, width, label, onPress)
    local button = ui.Button.new(parent)
    button.stylesheetID = id.StyleSheet.BUTTON_DEFAULT
    button:SetSize(width, 26)
    button:SetPos(x, y)
    button.label = label
    button:Subscribe(ui.Hook.ONBUTTONPRESSED, onPress)
    return button
end

local window = ui.GroupBox.new(screen)
window.stylesheetID = id.StyleSheet.DEFAULT
window:SetHeaderLayout(0, 0, 0, 0, ui.GroupBoxHeaderAlignMode.LEFT)
window:SetSize(WIDTH, 400)
window:SetPos(20, 90)
window.hidden = true

local summary = newText(window, 12, 10, WIDTH - 24, "Open your bank to read it.")

local rows = {}
for i = 1, ROWS do
    rows[i] = newText(window, 12, 16 + i * 19, WIDTH - 24, "")
end

local pageText = newText(window, 120, 276, 100, "")
local help = newText(window, 12, 306, WIDTH - 24, "")

local copyBox = ui.InputField.new(window)
copyBox.stylesheetID = id.StyleSheet.INPUT_DEFAULT
copyBox:Setup(ui.TextContentVisibilityMode.VISIBLE, ui.InputFieldFilterMode.NONE, LONGEST_TEXT)
copyBox:SetSize(WIDTH - 24, 26)
copyBox:SetPos(12, 328)

---------------------------------------------------------------------------------------------
-- Filling the window
---------------------------------------------------------------------------------------------

local function pageCount()
    return math.max(1, math.ceil(#items / ROWS))
end

local function showNames()
    for i = 1, ROWS do
        local item = items[(page - 1) * ROWS + i]
        rows[i].content = item and string.format("%s x %d", item.name, item.count) or ""
    end
    pageText.content = string.format("Page %d of %d", page, pageCount())
end

local function showPart()
    copyBox.content = parts[part] or ""
    if #parts > 1 then
        help.content = string.format("List %d of %d: click it, Ctrl+A, Ctrl+C", part, #parts)
    else
        help.content = "Click the list, Ctrl+A, Ctrl+C"
    end
end

-- Cuts the list into pieces. The game may allow less text in a box than we asked for,
-- so if the box did not keep a whole piece, try again with smaller ones.
local function makeParts()
    parts, part = list.parts(items, partSize), 1
    showPart()
    while parts[1] and copyBox.content ~= parts[1] and partSize > 25 do
        partSize = partSize // 2
        parts = list.parts(items, partSize)
        showPart()
    end
end

local function sameItems(a, b)
    if #a ~= #b then
        return false
    end
    for i = 1, #a do
        if a[i].id ~= b[i].id or a[i].count ~= b[i].count then
            return false
        end
    end
    return true
end

local function readBank()
    local found, left = list.read(Inventory.Find(config.Inv.BANK))
    if not found then
        -- The bank has not been opened yet, or was closed: keep what was read before.
        return
    end
    -- Leave the window alone if nothing changed, so text being copied stays selected.
    if sameItems(found, items) and left == placeholders then
        return
    end
    local firstRead = #items == 0
    items, placeholders = found, left
    page = math.min(page, pageCount())
    summary.content = string.format("%d items, %d placeholders left out", #items, placeholders)
    showNames()
    makeParts()
    if firstRead then
        window.hidden = false
    end
    print(string.format("BankList: read %d items", #items))
end

---------------------------------------------------------------------------------------------
-- Buttons
---------------------------------------------------------------------------------------------

local function turnPage(step)
    page = (page - 1 + step) % pageCount() + 1
    showNames()
end

newButton(window, 12, 272, 90, "Back", function() turnPage(-1) end)
newButton(window, WIDTH - 102, 272, 90, "Next", function() turnPage(1) end)

newButton(window, 12, 362, 100, "Read again", readBank)

newButton(window, 120, 362, 100, "Next list", function()
    if #parts > 0 then
        part = part % #parts + 1
        showPart()
    end
end)

-- A second way out, in case the game does not allow copying from the box.
newButton(window, 228, 362, 100, "To console", function()
    for _, text in ipairs(parts) do
        print(text)
    end
end)

-- Always on screen, to open and close the window.
newButton(screen, 20, 60, 90, "Bank List", function()
    window.hidden = not window.hidden
end)

---------------------------------------------------------------------------------------------
-- Noticing when the bank opens or changes
---------------------------------------------------------------------------------------------

local function onInventory(event)
    if event.inv.id == config.Inv.BANK.id then
        bankChanged = true
    end
end

Event.InventoryAdded.Subscribe("bankListAdded", onInventory)
Event.InventoryUpdated.Subscribe("bankListUpdated", onInventory)

-- Several changes can arrive in one tick, so read the bank at most once per tick.
Event.ServerLogic.Subscribe("bankListTick", function()
    if bankChanged then
        bankChanged = false
        readBank()
    end
end)
