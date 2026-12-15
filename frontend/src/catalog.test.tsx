import {afterEach,describe,it,expect,vi} from 'vitest';
import {cleanup,fireEvent,render,screen} from '@testing-library/react';
import {CatalogPreview,catalogPath,defaultFilters,readCatalog,safeImage,filterError,ProductImage,type Product} from './Catalog';
afterEach(()=>{cleanup();vi.unstubAllGlobals();});
describe('catalog experience',()=>{
 it('keeps complete filter snapshot in the encoded request',()=>{const q=new URLSearchParams(catalogPath('snow & board',{...defaultFilters,currency:'INR',max_price:'800',in_stock:true,product_type:'Snowboard'}).split('?')[1]);expect(q.get('query')).toBe('snow & board');expect(q.get('max_price')).toBe('800');expect(q.get('in_stock')).toBe('true');expect(q.get('catalog_view')).toBe('1');});
 it('rejects legacy API results that cannot prove filter support',()=>{expect(()=>readCatalog({items:[]} as never)).toThrow(/matching API release/);});
 it('requires currency for budget and rejects reversed limits',()=>{expect(filterError({...defaultFilters,max_price:'800'})).toMatch(/currency/);expect(filterError({...defaultFilters,currency:'INR',min_price:'900',max_price:'800'})).toMatch(/Minimum/);});
 it('allows only approved Shopify CDN images and shows fallback on image error',()=>{expect(safeImage('https://cdn.shopify.com.evil.test/x')).toBeUndefined();expect(safeImage('javascript:alert(1)')).toBeUndefined();render(<ProductImage product={{title:'Fixture',image:{url:'https://cdn.shopify.com/s/files/example.png',alt_text:'Fixture image'}} as Product}/>);fireEvent.error(screen.getByRole('img',{name:'Fixture image'}));expect(screen.getByText('Image unavailable')).toBeTruthy();});
 it('previews comparison without making requests or creating store links',()=>{const fetcher=vi.fn();vi.stubGlobal('fetch',fetcher);render(<CatalogPreview/>);fireEvent.click(screen.getByRole('button',{name:'Preview product cards'}));fireEvent.click(screen.getByRole('checkbox',{name:'Compare Sample product 1'}));fireEvent.click(screen.getByRole('checkbox',{name:'Compare Sample product 2'}));expect(screen.getByRole('table')).toBeTruthy();expect(screen.queryByRole('link')).toBeNull();expect(fetcher).not.toHaveBeenCalled();});
});
