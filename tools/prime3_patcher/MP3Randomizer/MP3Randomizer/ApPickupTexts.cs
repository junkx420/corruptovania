using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;

namespace MP3Randomizer;

// T65 (docs/AP_PICKUP_TEXTS_T65.md): one STRG per pickup whose acquisition text names the Archipelago item and its
// receiving player ("Map Bombs for Finder"). The patch tool formats and sanitizes the texts per language and passes
// them in a JSON file (--pickup-texts); this class only validates them, writes the STRGs and gives the MEMO object of
// each listed pickup the new STRG instead of the shared "Archipelago-Item" text (Item.AP_ITEM_MEMO_ID).
public static class ApPickupTexts
{
	public const string FORMAT_NAME = "metroidprime3-pickup-texts";

	public const int FORMAT_VERSION = 1;

	// Synthetic IDs, same pattern as Item.AP_ITEM_MEMO_ID (0x..000A) and ApItemModels (0x..0010-0x..0036):
	// 0xABCDABCDABCD0100 + pickup index (1-99), so 0x..0101-0x..0163.
	public const ulong ID_BASE = 0xABCDABCDABCD0100uL;

	// Longest text the patcher accepts per language, in UTF-8 bytes without the terminating NUL. The patch tool keeps
	// texts far shorter (docs/AP_PICKUP_TEXTS_T65.md 3.3); this limit only rejects broken input.
	public const int MAX_TEXT_BYTES = 255;

	// FourCC used in the JSON file -> language of the STRG writer. Vanilla STRGs of both regions carry exactly
	// ENGL, JAPN, GERM, FREN, SPAN, ITAL in this order (the order of the Language enum, which STRG.export follows).
	private static readonly Dictionary<string, Language> LANGUAGES = new Dictionary<string, Language>
	{
		["ENGL"] = Language.English,
		["JAPN"] = Language.Japanese,
		["GERM"] = Language.German,
		["FREN"] = Language.French,
		["SPAN"] = Language.Spanish,
		["ITAL"] = Language.Italian
	};

	public static ulong memo_id(int pickup_index)
	{
		if (pickup_index < 1 || pickup_index > 99)
		{
			throw new ArgumentOutOfRangeException(nameof(pickup_index), "pickup index must be 1-99");
		}
		return ID_BASE + (ulong)pickup_index;
	}

	// Pickup index -> language -> text. Throws InvalidDataException with a message naming the problem.
	public static Dictionary<int, Dictionary<Language, string>> load(string path)
	{
		string json;
		try
		{
			json = File.ReadAllText(path, new UTF8Encoding(false, true));
		}
		catch (DecoderFallbackException error)
		{
			throw new InvalidDataException($"T65: {path} is not valid UTF-8: {error.Message}");
		}
		return parse(json);
	}

	public static Dictionary<int, Dictionary<Language, string>> parse(string json)
	{
		JsonDocument document;
		try
		{
			document = JsonDocument.Parse(json);
		}
		catch (JsonException error)
		{
			throw new InvalidDataException("T65: pickup texts are not valid JSON: " + error.Message);
		}
		using (document)
		{
			JsonElement root = document.RootElement;
			if (root.ValueKind != JsonValueKind.Object)
			{
				throw new InvalidDataException("T65: pickup texts must be a JSON object");
			}
			if (!root.TryGetProperty("format", out JsonElement format) || format.ValueKind != JsonValueKind.String || format.GetString() != FORMAT_NAME)
			{
				throw new InvalidDataException($"T65: pickup texts need \"format\": \"{FORMAT_NAME}\"");
			}
			if (!root.TryGetProperty("version", out JsonElement version) || version.ValueKind != JsonValueKind.Number || !version.TryGetInt32(out int number) || number != FORMAT_VERSION)
			{
				throw new InvalidDataException($"T65: unsupported pickup texts version (this patcher reads {FORMAT_VERSION})");
			}
			if (!root.TryGetProperty("pickups", out JsonElement pickups) || pickups.ValueKind != JsonValueKind.Object)
			{
				throw new InvalidDataException("T65: pickup texts need a \"pickups\" object");
			}
			Dictionary<int, Dictionary<Language, string>> result = new Dictionary<int, Dictionary<Language, string>>();
			foreach (JsonProperty pickup in pickups.EnumerateObject())
			{
				if (!int.TryParse(pickup.Name, out int index) || index < 1 || index > 99 || index.ToString() != pickup.Name)
				{
					throw new InvalidDataException($"T65: pickup key \"{pickup.Name}\" is not an index 1-99");
				}
				if (result.ContainsKey(index))
				{
					throw new InvalidDataException($"T65: pickup {index} is listed twice");
				}
				result[index] = parse_languages(index, pickup.Value);
			}
			return result;
		}
	}

	private static Dictionary<Language, string> parse_languages(int index, JsonElement value)
	{
		if (value.ValueKind != JsonValueKind.Object)
		{
			throw new InvalidDataException($"T65: pickup {index}: texts must be an object {{\"ENGL\": \"...\", ...}}");
		}
		Dictionary<Language, string> texts = new Dictionary<Language, string>();
		foreach (JsonProperty entry in value.EnumerateObject())
		{
			if (!LANGUAGES.TryGetValue(entry.Name, out Language language))
			{
				throw new InvalidDataException($"T65: pickup {index}: unknown language \"{entry.Name}\" (known: {string.Join(", ", LANGUAGES.Keys)})");
			}
			if (entry.Value.ValueKind != JsonValueKind.String)
			{
				throw new InvalidDataException($"T65: pickup {index} {entry.Name}: text must be a string");
			}
			string text = entry.Value.GetString();
			validate_text(index, entry.Name, text);
			texts[language] = text;
		}
		if (!texts.ContainsKey(Language.English))
		{
			throw new InvalidDataException($"T65: pickup {index}: an ENGL text is required");
		}
		return texts;
	}

	private static void validate_text(int index, string language, string text)
	{
		if (string.IsNullOrEmpty(text))
		{
			throw new InvalidDataException($"T65: pickup {index} {language}: text is empty");
		}
		foreach (char c in text)
		{
			if (char.IsControl(c) || char.IsSurrogate(c))
			{
				throw new InvalidDataException($"T65: pickup {index} {language}: text contains U+{(int)c:X4}, which the patcher does not write");
			}
		}
		if (Encoding.UTF8.GetByteCount(text) > MAX_TEXT_BYTES)
		{
			throw new InvalidDataException($"T65: pickup {index} {language}: text is longer than {MAX_TEXT_BYTES} UTF-8 bytes");
		}
	}

	// Each pickup with a text must show an Archipelago placeholder: own MP3 items keep their own texts.
	public static void check_items(Dictionary<int, Dictionary<Language, string>> texts, ItemName[] items)
	{
		foreach (int index in texts.Keys.OrderBy(i => i))
		{
			if (index >= items.Length || !is_ap_item(items[index]))
			{
				string shown = index < items.Length ? items[index].ToString() : "nothing";
				throw new InvalidDataException($"T65: pickup {index} has a text but shows {shown}, not an Archipelago item");
			}
		}
	}

	public static bool is_ap_item(ItemName name)
	{
		return name == ItemName.APItem || ApItemModels.tier_of(name).HasValue;
	}

	// One STRG (one string, the languages given) per pickup, as Resource ready for PAK.modify_pak.
	public static Dictionary<ulong, Resource> build_resources(Dictionary<int, Dictionary<Language, string>> texts)
	{
		Dictionary<ulong, Resource> result = new Dictionary<ulong, Resource>();
		foreach (KeyValuePair<int, Dictionary<Language, string>> pickup in texts.OrderBy(p => p.Key))
		{
			ulong id = memo_id(pickup.Key);
			STRG strg = STRG.import();
			foreach (KeyValuePair<Language, string> text in pickup.Value)
			{
				strg.add_entry(text.Key, new string[1] { text.Value });
			}
			byte[] data = BinaryHelper.pad_to_multiple(strg.export(Version.MP3), byte.MaxValue, 64u);
			result[id] = Resource.to_resource(id, "STRG", 0u, data);
		}
		return result;
	}

	// Pickup index -> STRG ID for PickupPatches, and dependency entries (a STRG depends on nothing).
	public static Dictionary<int, ulong> memo_overrides(Dictionary<int, Dictionary<Language, string>> texts)
	{
		return texts.Keys.ToDictionary(index => index, memo_id);
	}

	public static void add_file_dependencies(Dictionary<ulong, Dependency[]> dictionary, IEnumerable<ulong> ids)
	{
		foreach (ulong id in ids)
		{
			dictionary[id] = new Dependency[0];
		}
	}
}
