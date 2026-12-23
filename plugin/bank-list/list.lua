-- Turns the contents of a bank into a list of items, and into text for the Bank sorter page.
-- Nothing here touches the game's windows, so it can be tested outside the game.

local list = {}

-- Reads an inventory. Returns the items in bank order, each {id, name, count}, and the
-- number of placeholders left out. Returns nil if the game has not loaded the inventory.
function list.read(inventory)
    if not inventory or inventory.isValid == false then
        return nil
    end
    local slots = inventory:GetSlots()
    if not slots then
        return nil
    end

    -- Empty slots may be missing from the table, so collect the filled ones and sort them.
    local filled = {}
    for index, slot in pairs(slots) do
        if slot and slot.obj and slot.obj.id and slot.obj.id >= 0 then
            filled[#filled + 1] = index
        end
    end
    table.sort(filled)

    local items, placeholders = {}, 0
    for _, index in ipairs(filled) do
        local slot = slots[index]
        if slot.count > 0 then
            items[#items + 1] = { id = slot.obj.id, name = slot.obj.name, count = slot.count }
        else
            -- A placeholder keeps an item's place in the bank after the last one is taken out.
            placeholders = placeholders + 1
        end
    end
    return items, placeholders
end

-- Splits the items into pieces of text to copy, with at most `size` items in each.
-- The Bank sorter reads "bank-ids: 385 995 end". Without the "end" it knows that the
-- text was cut short, and ignores the last number because it may be incomplete.
function list.parts(items, size)
    local parts = {}
    for first = 1, #items, size do
        local ids = {}
        for i = first, math.min(first + size - 1, #items) do
            ids[#ids + 1] = tostring(math.tointeger(items[i].id))
        end
        parts[#parts + 1] = "bank-ids: " .. table.concat(ids, " ") .. " end"
    end
    return parts
end

return list
